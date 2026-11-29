# Voice and Alexa: "what painting is showing?"

The add-on can say the title and artist from the placard out loud, so you can ask an Echo what is on the Frame TV. It uses the same words as the placard, so edit a picture's title or artist in the Library and the spoken answer follows.

Everything the add-on needs is built in. The only manual part is the Alexa routine (steps 4 and 5), because only the Alexa app can create one.

## What you need

- The **Alexa Devices** integration in Home Assistant (Settings > Devices & services). It gives every Echo a *Speak* and an *Announce* entity, for example `notify.kitchen_echo_speak`.
- **Home Assistant Cloud** (Nabu Casa) with the Alexa smart home skill enabled, so Alexa can see a script.
- The **Mosquitto** broker add-on (the add-on already uses it for its other Home Assistant entities).

## Set up

1. **Choose speakers.** Tick one or several. Alexa Speak and Announce entities are listed first; tick *Show every notify entity and service* to use anything else (for example a classic `notify.alexa_media_...` service or another speaker's notify entity). In the add-on open **Settings > Notifications > Voice**. Turn **Voice on**, tick the Echos that should speak (a normal *Speak* answers in one room; *Announce* plays a chime first and can reach several rooms) and press **Test the speakers**.
2. **Check the wording.** The two sentences are templates. `{title}`, `{artist}`, `{date}` and `{medium}` are filled in, and date, location and medium are added after the sentence unless you turn them off. Without an artist the second sentence is used. **Say it now** speaks whatever is on the TV.
3. **Create the script.** Press **Create the Home Assistant script for Alexa**. This makes `script.frame_tv_what_painting`, which just presses the add-on's *Announce Current Painting* button.
4. **Show it to Alexa.** In Home Assistant open Settings > Voice assistants > Expose, choose **Alexa** and add *What painting is showing*. In the Alexa app run *Discover devices* (or say "Alexa, discover devices"). Alexa treats the script as a scene.

You can already say **"Alexa, turn on What painting is showing"** (or "activate"). That is all a switch would give you too, so no extra switch is needed. A routine only adds a natural phrase:

5. **Make the routine (optional, for "what painting is showing").** Alexa app > More > Routines > **+**.
   1. *When this happens* > **Voice**, type `what painting is showing`, then Save.
   2. *Add action* > **Smart Home** > **Control scenes** (the wording varies a little between app versions) > choose **What painting is showing**.
   3. Save. Say: "Alexa, what painting is showing?"

## Every picture change, description, and the Now Playing button

- **Announce every time the picture changes** (off by default) reads the placard whenever a new picture goes on the TV. It stays quiet while your *night mode* switch is on (pick it in the Voice card, for example `input_boolean.night_mode_toggle`), during the *quiet hours* set under Settings > Display > Rotation, and when the TV is off or not showing art.
- **Also read the description** (on by default) reads the picture's description after the placard. Long ones are cut at a sentence end after about 600 characters.
- **Now Playing > Say it** speaks the current picture on demand. It, the Home Assistant script and the automatic announcements all need **Voice on**.

## Other ways to trigger it

- The button **Announce Current Painting** (`button.frame_tv_curator_announce_current_painting`) can go on a dashboard or in any automation.
- `POST api/announce` on the add-on does the same.
- Prefer to keep it all in Home Assistant? Import the blueprint instead of using the add-on's settings:
  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fbardlaabs%2Fframe-tv-curator%2Fblob%2Fmain%2Fblueprints%2Fscript%2Fframe_tv_curator%2Fannounce_current_painting.yaml)
  It reads the *Current Title* and *Current Artist* sensors and speaks on the speakers you pick (title and artist only).

## Night mode

In the Voice card, *Stay quiet while this is on (night mode)* takes any `input_boolean`, `switch` or `binary_sensor`. Leave it empty if you do not use one.

## Notes and limits

- Alexa cannot read a sensor aloud by itself, which is why a script and routine sit in between.
- Photos usually have no artist, so they are announced by title only (often the file name until you name the picture).
- It speaks the whole placard: title, artist, date, location and medium (each extra can be switched off). While the Bird Frame is on the TV it says "Local bird display."; for a test pattern it says so.
- If the script button says the announce button is missing, check that Mosquitto is running and restart the add-on.
