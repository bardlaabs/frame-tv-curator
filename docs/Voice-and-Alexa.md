# Voice and Alexa: "what painting is showing?"

The add-on can say the placard out loud: title, artist, date, location and medium, then the description. You can ask an Echo what is on the Frame TV, press a button, or have every new picture announced. It uses the same words as the placard, so edit a picture's details in the Library and the spoken answer follows.

Everything is built in. The only part you do by hand is the Alexa routine (step 5, optional), because only the Alexa app can create one.

## What you need

- A speaker that Home Assistant can talk to. For Alexa that is the core **Alexa Devices** integration (Settings > Devices & services), which gives every Echo a *Speak* and an *Announce* notify entity, for example `notify.kitchen_echo_speak`. Other speakers work if they have a notify entity or notify service.
- To ask Alexa by voice: **Home Assistant Cloud** (Nabu Casa) with the Alexa smart home skill enabled, so Alexa can see a script.
- The **Mosquitto** broker add-on (the add-on already uses it for its other Home Assistant entities).

## Set up

1. **Choose speakers.** In the add-on open **Settings > Notifications > Voice**, turn **Voice on** and tick one or several speakers. Alexa Speak and Announce entities are listed first (*Speak* answers in one room; *Announce* plays a chime first and can reach several rooms). Tick *Show every notify entity and service* to use anything else, such as a classic `notify.alexa_media_...` service. Press **Test the speakers**.
2. **Check the wording.** The two sentences are templates; `{title}`, `{artist}`, `{date}` and `{medium}` are filled in. The second sentence is used when there is no artist. Date, location, medium and description are added afterwards, each with its own switch. **Say it now** speaks whatever is on the TV.
3. **Create the script.** Press **Create the Home Assistant script for Alexa**. This makes `script.frame_tv_what_painting`, which just presses the add-on's *Announce Current Painting* button.
4. **Show it to Alexa.** In Home Assistant open Settings > Voice assistants > Expose, choose **Alexa** and add *What painting is showing*. In the Alexa app run *Discover devices*. Alexa treats the script as a scene, so you can already say **"Alexa, turn on What painting is showing"**.
5. **Make the routine (optional, for the natural phrase).** Alexa app > More > Routines > **+**.
   1. *When this happens* > **Voice**, type `what painting is showing`, then Save.
   2. *Add action* > **Smart Home** > **Control scenes** (the wording varies a little between app versions) > choose **What painting is showing**.
   3. Save. Say: "Alexa, what painting is showing?"

## Options

| Option | Default | What it does |
|---|---|---|
| Voice on | Off | Master switch for the button, the script and automatic announcements. |
| Speakers | none | One or more notify entities or services. |
| What to say (with / without an artist) | "This is {title}, by {artist}." / "This is {title}." | Sentence templates. |
| Also say the date / location / medium | On | Adds each after the sentence when the picture has it. |
| Also read the description | On | Reads the description after the placard. Cut at a sentence end after about 600 characters. |
| Announce every time the picture changes | Off | Reads the placard for each new picture. Stays quiet during the *quiet hours* (Settings > Display > Rotation), while the night-mode switch is on, and when the TV is off or not in Art Mode. |
| Stay quiet while this is on (night mode) | none | Any `input_boolean`, `switch` or `binary_sensor`. Leave empty if you do not use one. Asking by voice, the script or the button still speaks. |

Now Playing has a **Say it** button that speaks the current picture on demand.

## Other ways to trigger it

- The button **Announce Current Painting** (`button.frame_tv_curator_announce_current_painting`) can go on a dashboard or in any automation.
- `POST api/announce` on the add-on does the same.
- Prefer to keep it all in Home Assistant? Import the blueprint instead of using the add-on's settings:
  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fbardlaabs%2Fframe-tv-curator%2Fblob%2Fmain%2Fblueprints%2Fscript%2Fframe_tv_curator%2Fannounce_current_painting.yaml)
  It reads the *Current Title* and *Current Artist* sensors and speaks on the speakers you pick (title and artist only).

## Notes and limits

- Alexa cannot read a sensor aloud by itself, which is why a script (and optionally a routine) sits in between.
- Photos usually have no artist, so they are announced by title only (often the file name until you name the picture).
- While the Bird Frame is on the TV it says "Local bird display."; a test pattern is announced as a test pattern.
- If the script button says the announce button is missing, check that Mosquitto is running and restart the add-on.
