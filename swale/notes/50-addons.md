---
title: Add-ons
order: 50
summary: Optional extras, add-on updates, tests and roll-back
---
# Add-ons {#addons}

- The **Add-ons** tab installs optional extras: **TTS &amp; Ambience** and **AI Images**. Installing AI Images first asks which ComfyUI to use (one Swale found, another folder, or a separate copy it downloads). Removing one deletes its Python packages and Swale's own model copy - never model files Swale reused from elsewhere.
- Add-ons update on their own, without a new Swale: **Settings → Components &amp; updates** shows when a new version is out, or use **Install add-on package…** with a *swale-addon-…zip* file. Checking and installing a package runs in the background (a busy bar shows it), so the window keeps responding.
- **Every add-on update is tested.** Swale backs up the version you have, installs the new one, and then makes it do real work (TTS &amp; Ambience speaks a short test clip). If that fails, Swale **puts the previous version back by itself** and tells you in a pop-up - you stay on the version that worked.
- Swale keeps **one** backup per add-on. Once the new version has worked for a while (a few successful uses over about a week), the backup is deleted automatically to save space. Until then, **Roll back selected** returns to it.
- Add-on dependencies (like Kokoro's onnxruntime) are installed at their newest compatible versions, not pinned - the test clip is what makes that safe.
- Installed add-ons add their own pages to this manual (see the end of the sidebar).

## Heavy engines {#engines}

Add-ons that load a big model into memory get one **Start / Stop** button, for example **Start TTS engine (Kokoro)** / **Stop TTS engine (Kokoro)** or **Start image engine (ComfyUI)** / **Stop image engine (ComfyUI)**. Beside it a status line says **Running · using 0.8 GB** or **Stopped**. The engine never starts in the background on its own. Only pressing **Make audio** / **Generate** starts it, and the button shows that. Closing Swale always stops an engine Swale started. A ComfyUI you started yourself is never stopped.
