"""The TTS & Ambience section of Swale's Notes tab (ships with the add-on, so an updated
add-on package brings its own up-to-date help)."""

NOTES_HTML = """<h2>TTS &amp; Ambience</h2>
<ul>
<li><b>Voices</b>: pick 1, 2, 3 or 4 voices (Voice 2 starts as <b>af_bella</b>). With more than one, each row's slider sets its share of the blend and the percentages always add up to 100%. Presets save every voice, its weight, the speed and all ambience layers.</li>
<li><b>Preview</b> plays the whole voice mix. With 2+ voices a <b>Solo</b> group sits right beside it with <b>▶ 1</b> to <b>▶ 4</b>: each plays just that voice slot (at your speed) so you can hear what every voice adds. Press the same button again to stop.</li>
<li><b>Background ambience</b> is built from <b>layers</b> - as many as you like. Each layer has a sound dropdown (None, <b>Built-in ambience / tone</b>: pink noise, brown noise, soft rain, warm drone, binaural beats, isochronic tones - or <b>Custom audio file…</b>), its own settings and volume, a solo <b>▶</b> preview (about 10 seconds of just that layer) and a <b>×</b> remove button. Layer 1 can be set to None but not removed; press <b>+ Add layer</b> for more. Fade in / out apply to every layer.</li>
<li><b>Match isochronic to binaural</b>: tick it on an Isochronic layer and its carrier and pulse follow the first Binaural beats layer, so the two always agree. It is available once a Binaural layer exists.</li>
<li><b>Export format</b>: choose MP3 (320 / 256 / 192 / 160 / 128 kbps), FLAC, ALAC, WAV, Opus, AAC / M4A or Vorbis under the Make audio button; a small hint shows the file type and whether it is lossless. Older presets and settings with a single ambience still load as layer 1.</li>
<li><b>Binaural beats</b> play a slightly different pitch in each ear (default 200 Hz carrier, 6 Hz Theta beat) - use headphones. <b>Isochronic tones</b> pulse a single tone on and off (default 200 Hz, 10 Hz Alpha) and work on speakers. Both are editable.</li>
<li><b>Pronunciations</b>: click a cell to edit and press Tab to move between <i>Word</i> and <i>Spoken as</i>. <b>Add word</b> reuses an empty row instead of piling up blanks, and empty rows are tidied away.</li>
<li><b>Export Cleaned .txt…</b> applies your pronunciation rules to the script and saves a .txt you can use in any TTS app.</li>
<li>While a preview plays its button turns into <b>■</b> / <b>■ Stop preview</b>; press it to stop early.</li>
</ul>
""" + """<h2>Brainwave bands &amp; noise colours</h2>
<ul>
<li>The beat (binaural) or pulse (isochronic) rate picks the band: <b>Delta 0.5-4 Hz</b> (deep sleep), <b>Theta 4-8 Hz</b> (drowsy, meditative), <b>Alpha 8-13 Hz</b> (relaxed, calm focus), <b>Beta 13-30 Hz</b> (alert, active thinking), <b>Gamma 30-40 Hz</b> (intense focus). The carrier (40-1500 Hz) is just the pitch you hear; 100-250 Hz is gentle.</li>
<li><b>Pink noise</b> - even, like steady rain or wind; softer highs than white noise, good for focus and sleep. <b>Brown noise</b> - deeper rumble (waterfall, distant thunder), the most soothing. <b>Soft rain</b> - filtered noise with gentle droplets. <b>Warm drone</b> - a low, slowly moving chord.</li>
<li>Binaural beats need headphones (each ear gets its own pitch); isochronic tones work on speakers. Keep tones quiet under the voice - around -20 to -30 dB is plenty.</li>
</ul>
"""
