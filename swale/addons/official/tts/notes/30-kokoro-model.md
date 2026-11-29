---
title: Kokoro model files
order: 130
summary: Reusing, moving and deleting the voice model
---
# Kokoro model files {#kokoro-model}

- Installing TTS &amp; Ambience first looks for *kokoro-v1.0.onnx* and *voices-v1.0.bin* already on your computer (for example in ~/TTS, ~/kokoro… or the Hugging Face cache) and reuses them, skipping the ~335 MB download. Only the small Python packages are installed.
- **Settings → Kokoro TTS model** shows the folder in use; **Browse…** picks another, **Auto-detect** searches again.
- If Swale downloaded its own copy and another copy exists, **Delete local duplicate…** removes just Swale's copy (after a Yes/No check showing the exact files and size). The add-on stays installed.
