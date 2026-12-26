# Sample lab and stem splitter

Two apps in one folder, sharing one separation model:

- **Sample lab** (`Sample Lab.cmd`): cut, clean, name and organise samples from field recordings, videos and jams.
- **Stem splitter** (`Stem Splitter.cmd`): separate the instruments of one video or song and remix it. See below.

# Sample lab

Double-click **`Sample Lab.cmd`**. It opens in the browser; closing the black window stops it.

1. **Add** files or a folder (with subfolders), or drop them on the window. Originals are only read,
   never changed. Dropped files are copied to `samplelab_data/imports`.
2. **Select** by dragging in the waveform. Wheel zooms, shift+wheel or dragging with the
   middle button pans, the arrow keys jump from sound to sound, "Snap" catches beats or hits, and the
   bar buttons set a loop length from the BPM (4/4).
3. **Check** the detected BPM, pitch and scale. Every value can be corrected.
4. **Clean up** if needed (rumble, mains hum, noise, silence, level, fades) and listen with "Hear result".
5. **Save**. The name is built from the ticked parts: `003_kick_paperbasket_c#.wav`.

**Separate stems** works on the selection. The stems appear under the recording and can be cut the same way.

The **Library** tab searches, plays, renames, moves and deletes samples (to the Recycle Bin). Tick
several to compare them: keys 1-9 switch, at matched loudness.

## Good to know

- **Names:** number, type, original name, own name, stem, BPM, pitch, scale. Letters, digits, `#` and `_`
  only. Numbers count across the whole sample folder, or per folder (setting in the Library tab).
- **Facts travel with the file:** BPM, scale, source file and position are stored inside each saved WAV.
- **Nothing is overwritten.** A name that exists is refused.
- **BPM** can come out at half or double speed; use ÷2 and ×2. No steady beat means no BPM.
- **Scale** is most reliable for single lines such as bass. For full mixes treat it as a suggestion.
- **Mains hum removal** cuts narrow notches at 50, 100, 150 Hz and so on, which also thins a bass G.
- **Noise reduction** uses the quietest second of the recording as noise. Better: select a spot with
  only noise and press "Use selection as noise". Clean-up works on selections up to 10 minutes.
- **Disk:** compressed recordings are unpacked once into `samplelab_data/cache`, roughly 300 to 600 MB
  per hour. Removing a recording from the list frees it.
- Samples go to `samples/` unless you choose another folder in the Library tab.

# Stem splitter

Separates instruments out of videos and audio files, on this computer. 53 outputs, including
flute, clarinet, oboe, saxophone, violin, piano, guitars, drums and vocals.

## Use

Double-click **`Stem Splitter.cmd`**. The app opens in the browser; closing the black window stops it.

1. Drop in a video or audio file. Optionally limit it to a time range first.
2. The app listens for about a minute and preselects the instruments it hears.
3. Adjust the selection and press **Separate**.
4. Mute, solo and balance the tracks next to the video. Download single stems as WAV, or save
   the current mix as a WAV or as the video with the new sound (for example without the flute).

"Everything else" is the original minus the separated instruments. Files are kept in `library/`;
**Delete** in the app removes them.

## Command line

```powershell
.\.venv\Scripts\python.exe -m stemsplit split "concert.mp4" -s flute piano --video
.\.venv\Scripts\python.exe -m stemsplit split "concert.mp4" -s flute --start 60 --end 90 -q best
.\.venv\Scripts\python.exe -m stemsplit detect "concert.mp4"
.\.venv\Scripts\python.exe -m stemsplit instruments
```

## Good to know

- **Speed:** about 4 to 5 minutes per minute of audio on the Ryzen 5 7430U (no usable GPU), about
  8 with "Best". The number of instruments hardly matters, so pick them all in one go.
- **Best** overlaps the 10-second blocks by half instead of by one second.
- **Similar instruments** (flute, clarinet, harmonica) can claim the same sound. Pick only what is
  really playing, otherwise "Everything else" has that sound removed twice. If the flute stem has
  gaps, try "All woodwind".
- **Two of the same instrument** end up in one stem.

## Setup on another machine

Needs Python 3.13 and ffmpeg. `setup.ps1` installs the packages and downloads the model (1.37 GB,
checksum verified). `Stem Splitter.cmd` runs it by itself when something is missing.

Model: MVSep Mega 53 Stems v1 (BS-Roformer) by ZFTurbo, from
<https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/tag/v1.0.21>. The code
repository is MIT licensed; the release does not state separate terms for the weights.

Tests: `.\.venv\Scripts\python.exe -m pytest`

## License

The code here is under the [MIT license](LICENSE). It does not cover the model, which is downloaded separately.
