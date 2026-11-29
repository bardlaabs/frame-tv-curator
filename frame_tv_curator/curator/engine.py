"""Core: choose -> render -> push (TV + e-paper) -> state. Plus the rotation scheduler."""
import os, time, json, threading, logging, urllib.request, urllib.error
from . import config, library, picker, render, epaper, store, schedule, ha, weather
from .tv import TV
log = logging.getLogger("engine")
UNIT = {"minutes": 60, "hours": 3600, "days": 86400}

class Engine:
    def __init__(self, dry_run=False):
        self.opts = config.options()
        self.dry = dry_run or self.opts.get("dry_run")
        self.settings = store.settings()
        self.state = store.state()
        self.tv = TV(self.settings.get()["tv"], self.dry)
        from .ambient import Ambient
        self.ambient = Ambient(self)
        from .presence import Presence
        self.presence = Presence(self)
        self.lock = threading.RLock()
        self.listeners = []
        self.last_error = None
        self._stop = threading.Event()
        self.activity = {"phase": "idle", "detail": "", "since": time.time()}
        self._tvc = (0, "")
        self._fail_since = None; self._notified = False

    # ---- "TV unreachable" notification: a push to a TV that Home Assistant says is on keeps failing
    def send_notice(self, title, message):
        n = self.settings.get().get("notify") or {}
        svc = (n.get("service") or "").strip()
        if not svc.startswith("notify.") or self.dry:
            return False, "no notify service chosen" if not svc.startswith("notify.") else "dry run"
        try:
            ha.call("notify", svc.split(".", 1)[1], {"title": title, "message": message})
            return True, "sent"
        except Exception as e:
            log.warning("notification failed: %s", e)
            return False, str(e)

    # ---- voice: say what is on the TV on smart speakers
    def voice_text(self):
        """The placard words for the picture on the TV, e.g. 'This is The Starry Night, by Vincent van Gogh.'"""
        d = self.state.get(); sh = d.get("showing") or {"kind": "image"}
        kind = sh.get("kind", "image")
        if kind == "birdframe":
            return {"ok": True, "text": "Local bird display."}
        if kind != "image":
            return {"ok": True, "text": "A test pattern is on the TV."}
        if not d.get("current"):
            return {"ok": False, "text": "Nothing from your library is on the TV right now."}
        v = self.settings.get().get("voice") or {}
        sc = library.load_sidecar(d["current"])
        from . import render
        artist, title, date, medium, _c = render.card_fields(sc)
        if not title:
            title = library.display_info(d["current"], sc).get("name") or ""
        if not title or title.lower() in render.UNTITLED:
            title = "an untitled picture"
        tpl = (v.get("say") if artist else v.get("say_no_artist")) or ("This is {title}, by {artist}." if artist else "This is {title}.")
        try:
            text = tpl.format(title=title, artist=artist, date=date, medium=medium)
        except (KeyError, IndexError, ValueError):
            text = ("This is %s, by %s." % (title, artist)) if artist else ("This is %s." % title)
        loc = render.card_location(sc)
        for key, val in (("add_date", date), ("add_location", loc), ("add_medium", medium)):
            if v.get(key, True) and val and val not in text:
                text = text.rstrip(".") + ". " + str(val).rstrip(".") + "."
        desc = " ".join(str(sc.get("description") or "").split())
        if v.get("add_description", True) and desc:
            if len(desc) > 600:                      # keep the speech to about a minute: cut at a sentence end
                cut = desc[:600]; i = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
                desc = cut[:i + 1] if i > 200 else cut.rsplit(" ", 1)[0] + "."
            text = text.rstrip() + " " + desc
        return {"ok": True, "text": text}

    def announce(self, targets=None, text=None):
        v = self.settings.get().get("voice") or {}
        if not text and targets is None and not v.get("enabled"):
            return {"ok": False, "text": "", "message": "Voice is off. Turn it on in Settings > Notifications > Voice."}
        targets = targets if targets is not None else (v.get("targets") or [])
        r = {"ok": True, "text": text} if text else self.voice_text()
        if not targets:
            return {"ok": False, "text": r["text"], "message": "No speakers chosen in Settings > Notifications > Voice"}
        if self.dry:
            return {"ok": False, "text": r["text"], "message": "dry run"}
        sent, errs = [], []
        for t in targets:
            try:
                if t.startswith("notify.") and t in {s.get("entity_id") for s in ha.states() if s.get("entity_id", "").startswith("notify.")}:
                    ha.call("notify", "send_message", {"entity_id": t, "message": r["text"]})
                elif t.startswith("notify."):
                    svc = t.split(".", 1)[1]            # a classic notify service (e.g. the Alexa Media Player integration needs type=tts)
                    ha.call("notify", svc, dict({"message": r["text"]}, **({"data": {"type": "tts"}} if svc.startswith("alexa_media") else {})))
                else:
                    errs.append(t + ": not a notify entity"); continue
                sent.append(t)
            except Exception as e:
                log.warning("voice to %s failed: %s", t, e); errs.append("%s: %s" % (t, e))
        return {"ok": bool(sent), "text": r["text"], "sent": sent, "message": ("; ".join(errs) if errs else "spoken on %d speaker(s)" % len(sent))}

    def _announce_change(self, img_id):
        """Optional: read the placard when a new picture goes up. Not in quiet hours; only when the TV took the picture in Art Mode."""
        v = self.settings.get().get("voice") or {}
        if not (v.get("enabled") and v.get("on_change") and v.get("targets")) or self.dry or self.in_quiet_hours():
            return
        q = (v.get("quiet_entity") or "").strip()      # e.g. input_boolean.night_mode_toggle: stay quiet while it is on
        if q and (ha.get_state(q, quiet=True) or {}).get("state") in ("on", "home", "true"):
            return
        if getattr(self, "_last_spoken", None) == (img_id, int(time.time() // 30)):
            return
        self._last_spoken = (img_id, int(time.time() // 30))
        def go():
            try:
                self.announce()
            except Exception:
                log.exception("announce on change")
        threading.Thread(target=go, daemon=True).start()

    SCRIPT_ID = "frame_tv_what_painting"

    def create_voice_script(self):
        """One click: make the Home Assistant script 'What painting is showing' that presses the add-on's announce button.
        Expose that script to Alexa (Home Assistant Cloud) and call it from an Alexa routine."""
        if self.dry:
            return {"ok": False, "message": "dry run"}
        btn = next((s["entity_id"] for s in ha.states() if s.get("entity_id", "").startswith("button.") and s["entity_id"].endswith("announce_current_painting")), "")
        if not btn:
            return {"ok": False, "message": "The 'Announce Current Painting' button is not in Home Assistant yet. It comes from MQTT: install and start the Mosquitto broker, then restart this add-on."}
        cfg = {"alias": "What painting is showing", "icon": "mdi:account-voice", "mode": "single",
               "description": "Created by the Frame TV Curator add-on. Speaks the title and artist of the picture on the Frame TV on the speakers chosen in the add-on settings.",
               "sequence": [{"action": "button.press", "target": {"entity_id": btn}}]}
        try:
            ha._req("POST", "/config/script/config/" + self.SCRIPT_ID, cfg)
            ha.call("script", "reload", {})
        except Exception as e:
            log.warning("create voice script: %s", e)
            return {"ok": False, "message": "Could not create the script: %s" % e}
        return {"ok": True, "entity": "script." + self.SCRIPT_ID, "message": "Created script.%s" % self.SCRIPT_ID}

    def _note_fail(self):
        if self._fail_since is None:
            self._fail_since = time.time()

    def _note_ok(self):
        n = self.settings.get().get("notify") or {}
        if self._notified and n.get("enabled") and n.get("on_recovery", True):
            self.send_notice("Frame TV is back", "The Frame TV is accepting pictures again.")
        self._fail_since = None; self._notified = False

    def _check_notify(self):
        n = self.settings.get().get("notify") or {}
        if not n.get("enabled") or self._fail_since is None or self._notified:
            return
        mins = float(n.get("minutes") or 15)
        if time.time() - self._fail_since >= mins * 60:
            ok, _ = self.send_notice("Frame TV is not responding", "Pictures have failed to reach the Frame TV for %d minutes (%s)." % (mins, (self.last_error or "no details")[:120]))
            self._notified = True if ok else self._notified
            if not ok:
                self._fail_since = time.time() - mins * 60 + 600     # try again in 10 minutes

    def _check_push_hung(self):
        """A push that never finishes (the TV's art service stops answering mid-upload) holds the only TV connection and the
        engine for good. Restart the add-on once in a while to abort it; state and the presence flag are saved on disk."""
        a = self.activity
        t = self.settings.get().get("tv") or {}
        if self.dry or not t.get("self_heal", True) or a.get("phase") != "pushing" or time.time() - a.get("since", time.time()) < 240:
            return
        d = self.state.get()
        if time.time() - float(d.get("watchdog_restart_ts") or 0) < 1800:
            return
        d["watchdog_restart_ts"] = time.time(); self.state.data = d; self.state.save()
        log.error("a push to the TV has been running for %d s: restarting the add-on to abort it", time.time() - a["since"])
        if (self.settings.get().get("notify") or {}).get("enabled"):
            self.send_notice("Frame TV: restarting the add-on", "A picture upload to the Frame TV hung for 4 minutes; the add-on is restarting itself to recover.")
        try:
            urllib.request.urlopen(urllib.request.Request("http://supervisor/addons/self/restart", data=b"", method="POST",
                                   headers={"Authorization": "Bearer " + os.environ.get("SUPERVISOR_TOKEN", "")}), timeout=15)
        except Exception as e:
            log.warning("self-restart failed: %s", e)

    def _check_stuck(self):
        """The TV is on but its Art Mode stays unreadable (Home Assistant's Art connection wedged, TV busy): reload the
        integration once in a while to clear it, and say so."""
        t = self.settings.get().get("tv") or {}
        if self.dry or not t.get("self_heal", True):
            return
        mins = float(t.get("heal_after_minutes") or 5)
        if self.tv.stuck_for() < mins * 60 or time.time() - self.tv.last_heal < 1800:
            return
        self.tv.last_heal = time.time()
        ok, msg = self.tv.heal()
        log.warning("Art Mode status unreadable for %d min: %s", self.tv.stuck_for() // 60, msg)
        if (self.settings.get().get("notify") or {}).get("enabled"):
            self.send_notice("Frame TV: Art Mode status stuck", "The Frame TV is on but its Art Mode could not be read for %d minutes, so pictures were not changing. The add-on %s." % (self.tv.stuck_for() // 60, msg))

    def _act(self, phase, detail=""):
        self.activity = {"phase": phase, "detail": detail, "since": time.time()}

    # ---- rendering
    def render_image(self, img_id, force=False):
        s = self.settings.get()
        sc = library.load_sidecar(img_id)
        crop = (self.active_source()[1] or {}).get("crop")
        saved = ((sc.get("edit") or {}).get("saved_crops") or {}).get(crop) if crop else None
        if saved:      # the active schedule asks for a named crop that this picture has
            sc = dict(sc); sc["edit"] = {"rotate": saved.get("rotate") or 0, "straighten": saved.get("straighten") or 0,
                                           "crop": {k: saved[k] for k in ("x", "y", "w", "h")}}
        return render.render(library.abspath(img_id), sc, settings=s["display"],
                             cache_dir=config.RENDER_DIR, force=force)

    # ---- display
    def show(self, img_id, record=True, force_push=False, bird=False):
        try:
            return self._show(img_id, record, force_push, bird)
        finally:
            self._act("idle")

    def _show(self, img_id, record=True, force_push=False, bird=False):
        with self.lock:
            s = self.settings.get()
            name = library.display_info(img_id).get("name") or img_id
            self._act("checking", "Checking the TV")
            ok, why = self.tv.ready()
            if not ok and self.tv.unknown_since:          # TV is on but its Art Mode cannot be read: counts as a failure to notify about
                self.last_error = why; self._note_fail()
            elif not ok and not self._notified:
                self._fail_since = None
            library.ensure_sidecar(img_id)
            if ok or force_push:        # the e-paper is slow: start it now, in parallel with the TV render/upload
                threading.Thread(target=self._epaper, args=(s["epaper"], library.load_sidecar(img_id)), daemon=True).start()
            self._act("rendering", "Preparing \u201c%s\u201d (rendering 4K)" % name)
            t0 = time.time()
            jpg = self.render_image(img_id)
            log.info("rendered %s in %.1fs", img_id, time.time() - t0)
            sc = library.load_sidecar(img_id)
            result = {"image": img_id, "rendered": jpg, "tv": why}
            if ok:
                try:
                    st = self.state.get()
                    self._act("pushing", "Sending \u201c%s\u201d to the TV" % name)
                    t0 = time.time()
                    cid, info = self._tv_push(jpg, img_id, sc)
                    log.info("%s %s in %.1fs%s", "reused on TV:" if info.get("reused") else "pushed", img_id, time.time() - t0,
                             (" (cache %d)" % info["cached"]) if info.get("cached") is not None else "")
                    result["tv"] = "pushed"
                    self.last_error = None
                    self._note_ok()
                except Exception as e:
                    log.exception("push failed")
                    self.last_error = str(e)
                    self._note_fail()
                    result["tv"] = f"error: {e}"
                    return result
            else:
                log.info("skip TV push: %s", why)
                if not force_push:
                    self._note_pending(img_id)
                    return result
            self._record(img_id, record, bird)
            self._notify()
            if ok and record:
                self._announce_change(img_id)
            try:
                self._peek_next()
            except Exception:
                log.exception("peek next")
            return result

    def _epaper(self, cfg, sc):
        try:
            epaper.push(cfg, sc, dry_run=self.dry)
        except Exception:
            log.exception("e-paper push")

    def _note_pending(self, img_id):
        d = self.state.get(); d["pending"] = img_id; self.state.data = d; self.state.save()

    def _record(self, img_id, record, bird=False):
        d = self.state.get()
        d["current"] = img_id
        d["showing"] = {"kind": "image"}
        if record and not bird:
            d["since_bird"] = d.get("since_bird", 0) + 1
        d["pending"] = None
        d["last_change"] = time.time()
        if record:
            h = d["history"][: d["pos"] + 1] if d["pos"] >= 0 else d["history"]
            h.append(img_id)
            d["history"] = h[-100:]
            d["pos"] = len(d["history"]) - 1
        self.state.data = d; self.state.save()

    def _tv_push(self, jpg, img_id, sc=None):
        """Send a rendered picture to the TV, with or without the TV-side cache. Returns (content_id, info)."""
        st = self.state.get()
        cc = (self.settings.get().get("tv") or {}).get("cache") or {}
        cache = st.get("tv_cache") or []
        if cc.get("enabled"):
            fav = bool(((sc or {}).get("flags") or {}).get("favorite"))
            cid, cache, info = self.tv.push_cached(jpg, img_id, fav, cache, cc, st.get("tv_ids", []))
            d = self.state.get(); d["tv_cache"] = cache; d["tv_ids"] = []
        else:
            cid = self.tv.push(jpg, list(st.get("tv_ids", [])) + [e["cid"] for e in cache])
            info = {"reused": False, "cached": None}
            d = self.state.get(); d["tv_cache"] = []; d["tv_ids"] = [cid]
        self.state.data = d; self.state.save()
        return cid, info

    def tv_cache_status(self):
        st = self.state.get()
        cc = (self.settings.get().get("tv") or {}).get("cache") or {}
        return {"enabled": bool(cc.get("enabled")),
                "entries": [{"id": e["id"], "ts": e.get("ts"), "fav": bool(e.get("fav"))} for e in sorted(st.get("tv_cache") or [], key=lambda e: -e.get("ts", 0))]}

    def tv_cache_clear(self):
        with self.lock:
            st = self.state.get()
            n = self.tv.clear_cache([e["cid"] for e in st.get("tv_cache") or []])
            d = self.state.get(); d["tv_cache"] = []; self.state.data = d; self.state.save()
            return {"removed": n}

    def _push_pattern(self, kind, name, img, detail):
        with self.lock:
            ok, why = self.tv.ready()
            if not ok:
                return {"error": why}
            try:
                self._act("pushing", detail)
                os.makedirs(config.RENDER_DIR, exist_ok=True)
                path = os.path.join(config.RENDER_DIR, name)
                img.save(path, "JPEG", quality=95, subsampling=0)
                cid = self.tv.push(path, self.state.get().get("tv_ids", []))
                d = self.state.get(); d["tv_ids"] = [cid]; d["last_change"] = time.time(); d["showing"] = {"kind": kind}
                self.state.data = d; self.state.save()
                return {"tv": "pushed"}
            finally:
                self._act("idle")

    def calibrate(self):
        """Push the overscan test grid to the TV (rotation is held off for one interval)."""
        return self._push_pattern("calibration", "_calibration.jpg", render.render_calibration(), "Sending the calibration grid to the TV")

    def colorbars(self):
        """Push SMPTE color bars (rotation is held off for one interval; use Resend to go back)."""
        return self._push_pattern("colorbars", "_colorbars.jpg", render.render_colorbars(), "Sending SMPTE color bars to the TV")

    def resend(self):
        """Render and push the current image again without changing the rotation history."""
        cur = self.state.get().get("current")
        if not cur:
            return {"error": "nothing is showing yet"}
        return self.show(cur, record=False)

    def next(self):
        with self.lock:
            self._act("choosing", "Choosing the next image")
            d = self.state.get()
            if d["pos"] < len(d["history"]) - 1:      # redo after previous
                img = d["history"][d["pos"] + 1]
                r = self.show(img, record=False)
                d = self.state.get(); d["pos"] += 1; self.state.data = d; self.state.save()
                return r
            img = self._peek_next()
            if not img:
                self._act("idle")
                return {"error": "no eligible images in source"}
            d = self.state.get(); d["next"] = None; self.state.data = d; self.state.save()
            if img == d.get("current") and (d.get("showing") or {}).get("kind", "image") == "image":
                d["last_change"] = time.time(); self.state.data = d; self.state.save()      # only one image to show: nothing to resend
                self._safe_peek()
                return {"image": img, "tv": "unchanged (only one image in this source)"}
            return self.show(img)

    def active_source(self):
        """(source, rule) - the active schedule rule's source, else the normal rotation source."""
        s = self.settings.get()
        r = schedule.active_rule(s.get("schedules"))
        return (schedule.source_of(r), r) if r else (s["source"], None)

    def _peek_next(self):
        """Choose the next image ahead of time (so the UI can show it); the choice is kept until it is used."""
        with self.lock:
            src, _r = self.active_source()
            d = self.state.get()
            key = picker.source_key(src)
            nid = d.get("next")
            if nid and d.get("next_key") == key and os.path.exists(library.abspath(nid)) \
                    and not (library.load_sidecar(nid).get("flags") or {}).get("exclude"):
                return nid
            nid = picker.next_id(src, d, avoid=d.get("current"), prefer=weather.prefer(self.settings.get()))
            d["next"], d["next_key"] = nid, key
            self.state.data = d; self.state.save()
            return nid

    def invalidate_next(self):
        d = self.state.get(); d["next"] = None; self.state.data = d; self.state.save()
        threading.Thread(target=self._safe_peek, daemon=True).start()

    def _safe_peek(self):
        try:
            self._peek_next()
        except Exception:
            log.exception("peek next")

    def previous(self):
        with self.lock:
            d = self.state.get()
            if d["pos"] <= 0:
                return {"error": "no earlier image"}
            img = d["history"][d["pos"] - 1]
            r = self.show(img, record=False)
            d = self.state.get(); d["pos"] -= 1; self.state.data = d; self.state.save()
            return r

    # ---- scheduler
    def interval_s(self):
        r = self.settings.get()["rotation"]
        return max(60, int(float(r["value"]) * UNIT.get(r["unit"], 60)))

    def in_quiet_hours(self):
        q = self.settings.get()["rotation"].get("quiet_hours")
        if not q or "-" not in q:
            return False
        a, b = q.split("-")
        now = time.strftime("%H:%M")
        return (a <= now < b) if a < b else (now >= a or now < b)

    def forget(self, img_id):
        """Remove a deleted image from the history and shuffle bags."""
        with self.lock:
            d = self.state.get()
            h, pos = d.get("history", []), d.get("pos", -1)
            keep = [x for x in h if x != img_id]
            d["pos"] = max(-1, pos - sum(1 for x in h[:pos + 1] if x == img_id))
            d["history"] = keep
            for k, b in (d.get("bags") or {}).items():
                d["bags"][k] = [x for x in b if x != img_id]
            self.state.data = d; self.state.save()

    # ---- Bird Frame interleave
    def _bird_due(self, d, bf):
        if not bf.get("enabled"):
            return False
        n, m = int(bf.get("every_n") or 0), float(bf.get("every_minutes") or 0)
        return (n > 0 and d.get("since_bird", 0) >= n) or (m > 0 and time.time() - d.get("last_bird_ts", 0) >= m * 60)

    def show_bird(self):
        """Show the bird image now for `duration_minutes`, then the normal rotation resumes. Live mode asks the Bird Frame add-on to render and push its collage."""
        with self.lock:
            bf = self.settings.get()["birdframe"]
            dur = float(bf.get("duration_minutes") or 0) * 60 or self.interval_s()
            d = self.state.get(); d["since_bird"] = 0; d["last_bird_ts"] = time.time(); self.state.data = d; self.state.save()
            if bf.get("source") == "folder":
                img = picker.next_id({"mode": "folder", "folder": bf.get("folder") or "birds"}, d)
                self.state.data = d; self.state.save()
                if not img:
                    return {"error": "no images in the bird folder"}
                r = self.show(img, bird=True)
            else:
                ok, why = self.tv.ready()
                if not ok:
                    return {"error": why}
                base = "http://%s:%s" % (bf.get("host") or "local-birdframe-local", bf.get("port") or 8099)
                try:
                    self._act("pushing", "Asking Bird Frame to render and show the bird collage")
                    t0 = json.load(urllib.request.urlopen(base + "/status", timeout=10)).get("last_push_ts", 0)
                    urllib.request.urlopen(urllib.request.Request(base + "/push-now", data=b"", method="POST"), timeout=10)
                    for _ in range(60):
                        time.sleep(2)
                        if json.load(urllib.request.urlopen(base + "/status", timeout=10)).get("last_push_ts", 0) > t0:
                            break
                    else:
                        raise RuntimeError("Bird Frame did not finish in 2 minutes")
                    d = self.state.get(); d["showing"] = {"kind": "birdframe"}; d["last_change"] = time.time()
                    self.state.data = d; self.state.save(); self._notify()
                    r = {"tv": "pushed", "image": "birdframe"}
                except Exception as e:
                    log.warning("bird frame failed: %s", e)
                    if isinstance(e, urllib.error.URLError):
                        msg = ("the Bird Frame add-on is not running (%s). Start it under Settings > Add-ons, and give it a long update "
                               "interval so it does not change the TV itself \u2014 or switch Bird source to \u201cImage from a folder\u201d." % base)
                    else:
                        msg = str(e)
                    self.last_error = "Bird Frame: %s" % msg
                    return {"error": self.last_error}
                finally:
                    self._act("idle")
            d = self.state.get(); d["bird_until"] = time.time() + dur; self.state.data = d; self.state.save()
            return r

    def loop(self):
        while not self._stop.wait(5):
            try:
                self._check_notify()
                self._check_stuck()
                self._check_push_hung()
                s = self.settings.get()
                if not s["enabled"] or self.in_quiet_hours():
                    continue
                d = self.state.get()
                now = time.time()
                if d.get("bird_until"):
                    if now < d["bird_until"]:
                        continue                                   # bird image is up; hold normal rotation
                    d["bird_until"] = None; self.state.data = d; self.state.save()
                    self.next()                                    # duration over: back to the art
                    continue
                _src, rule = self.active_source()
                rid = (rule.get("id") or rule.get("name")) if rule else None
                if rid != d.get("active_rule"):                   # a schedule started or ended: change right away
                    d["active_rule"] = rid; d["next"] = None; self.state.data = d; self.state.save()
                    log.info("schedule %s", ("started: " + rule.get("name", rid)) if rule else "ended")
                    self.next()
                    continue
                due = now - d.get("last_change", 0) >= self.interval_s()
                if d.get("pending"):      # wanted to change while the TV wasn't in Art Mode
                    self.show(d["pending"])
                elif due:
                    if self._bird_due(d, s.get("birdframe") or {}):
                        r = self.show_bird()
                        if r.get("error"):
                            log.warning("bird interleave skipped: %s", r["error"])
                            d = self.state.get(); d["last_bird_ts"] = now; self.state.data = d; self.state.save()
                            self.next()
                    else:
                        self.next()
            except Exception:
                log.exception("scheduler")

    def start(self):
        def prep():
            library.ensure_all()
            self._safe_peek()
            library.fill_location_names()
        def scanner():          # pick up files added from outside (SMB share, scripts); never blocks the scheduler
            while not self._stop.wait(60):
                try:
                    library.scan()
                    library.warm_facts()
                    b = library.list_backups()
                    if not b or time.time() - b[0]["mtime"] > 86400:       # automatic daily backup of sidecars + settings
                        log.info("backup: %s", library.backup_all())
                except Exception:
                    log.exception("library scan / backup")
        threading.Thread(target=prep, daemon=True).start()
        threading.Thread(target=scanner, daemon=True).start()
        threading.Thread(target=self.loop, daemon=True).start()

    def status(self):
        d = self.state.get()
        info = library.display_info(d["current"]) if d.get("current") else {}
        return {"current": d.get("current"), "title": info.get("name"), "artist": info.get("artist"),
                "folder": info.get("folder"), "file": info.get("file"),
                "last_change": d.get("last_change"), "interval_s": self.interval_s(),
                "enabled": self.settings.get()["enabled"], "pending": d.get("pending"),
                "dry_run": self.dry, "last_error": self.last_error,
                "tv": self._tv_text(), "tv_mode": self._tv_mode(), "activity": dict(self.activity, elapsed=time.time() - self.activity["since"]),
                "due_in": (d.get("last_change", 0) + self.interval_s()) - time.time(), "server_time": time.time(),
                "showing": (d.get("showing") or {"kind": "image"}), "schedule": (self.active_source()[1] or {}).get("name"), "bird_until": d.get("bird_until"), "next": self._next_info(d), "ambient": self.ambient.status(), "presence": self.presence.status()}

    def _next_info(self, d):
        h, pos = d.get("history", []), d.get("pos", -1)
        nid = h[pos + 1] if pos < len(h) - 1 else d.get("next")
        if not nid or not os.path.exists(library.abspath(nid)):
            return None
        return {"id": nid, "name": library.display_info(nid).get("name")}

    def _tv_mode(self):
        """'art' | 'tv' | 'off' | 'unknown', cached for a few seconds."""
        c = getattr(self, "_tvm", (0, "unknown"))
        if time.time() - c[0] < 8:
            return c[1]
        try:
            info = ha.tv_info(self.settings.get()["tv"]["entity"])
            st, am = info.get("state"), info.get("art_mode")
            m = "off" if st in ("off", "standby") else ("art" if (st == "on" and am == "on") else ("tv" if st == "on" and am == "off" else "unknown"))
        except Exception:
            m = "unknown"
        self._tvm = (time.time(), m)
        return m

    def _tv_text(self):
        busy = self.activity["phase"] != "idle"
        if busy or time.time() - self._tvc[0] < 8:
            return self._tvc[1] or "checking…"
        self._tvc = (time.time(), self.tv.ready()[1])
        return self._tvc[1]

    def _notify(self):
        for f in self.listeners:
            try: f(self.status())
            except Exception: pass
