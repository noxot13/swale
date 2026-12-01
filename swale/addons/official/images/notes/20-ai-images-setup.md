---
title: AI Images - installing
order: 121
summary: Use your ComfyUI or let Swale download one
---
# Installing AI Images {#ai-images-install}

In the **Add-ons** tab, press **Install** next to **AI Images**. A window asks which ComfyUI to use:

- **Use the ComfyUI Swale found.** Swale looks in the usual places:
<!-- linux -->
  - *~/ComfyUI* (and *~/AI/ComfyUI*, *~/Applications/ComfyUI*, */opt/ComfyUI*)
  - **Stability Matrix**: *~/.local/share/StabilityMatrix/Packages/…*, the library folder you chose in Stability Matrix, and portable *StabilityMatrix…/Data/Packages* folders
<!-- /linux -->
<!-- windows -->
  - *C:\ComfyUI*, *C:\ComfyUI_windows_portable* (and on D: / E:, your Desktop and Downloads)
  - the **ComfyUI Desktop** app
  - **Stability Matrix**: *%APPDATA%\StabilityMatrix*, its library folder, and portable *StabilityMatrix…\Data\Packages* folders on any drive (for example *D:\AI\StabilityMatrix-win-x64\Data\Packages\ComfyUI*)
<!-- /windows -->

  Pick the one you use. Nothing big is downloaded, and your models, LoRAs and custom nodes are used as they are. Swale runs ComfyUI with its own Python (its *venv* / *.venv* folder, or the portable build's *python_embeded*). If it can't find that Python, it asks you to pick it.
- **Use a ComfyUI in another folder:** browse to the folder that contains ComfyUI's *main.py*.
- **Download a separate ComfyUI just for Swale.** Swale downloads the newest ComfyUI plus the **PyTorch build that fits your graphics card** into its own folder:
  - **NVIDIA:** PyTorch for CUDA 13.0 (CUDA 12.6 with older drivers)
  - **AMD on Linux:** PyTorch for ROCm 7.2
  - **Built-in AMD graphics on Linux (Radeon 780M, 680M, Vega):** ROCm doesn't list these chips, so Swale runs them as the nearest supported one (*HSA_OVERRIDE_GFX_VERSION*, e.g. 11.0.0 for a 780M). Your own *HSA_OVERRIDE_GFX_VERSION* always wins. They share the computer's memory - small models (SD 1.5, Anima Turbo) work best.
  - **Intel Arc:** PyTorch for XPU
  - **No supported card:** the processor (CPU). This works, but takes minutes per picture.
  - **AMD on Windows:** AMD's own PyTorch for Windows (ROCm), picked for your card: Radeon RX 9000 / 7000 (and the PRO versions), and Ryzen AI Max / 300 built-in graphics. Older cards (RX 6000, Radeon 780M / 680M) are in AMD's *preview* list - Swale uses it and tests the card afterwards. The card list comes from Swale's signed online list (built-in copy when offline), so new cards work without a new Swale. Not on the list? Swale offers the processor, or use a ComfyUI with AMD support (ComfyUI Desktop) and choose **Use the ComfyUI Swale found**.
  - After installing, Swale **tests the graphics** with a tiny calculation. If that fails, pictures are made on the processor and the Engine card says so; **Try the graphics again** tests once more (for example after a driver update).

  That's about 2-6 GB, depending on the card. **PyTorch and ComfyUI are never part of Swale itself**, so Swale's own download stays small. Models are only downloaded when you ask (**Get models…**). Put your model files in *models* in Swale's AI Images folder (the tab shows the exact path), or add your existing models folder under **Advanced → Extra models folder**.

**Advanced** (in the same window, or later with **Change ComfyUI…**):

- **Extra models folder:** another folder to take models from, such as Stability Matrix's *Data/Models* or a second drive. ComfyUI's folder names (*checkpoints*, *loras*, *vae*, …) and Stability Matrix's (*StableDiffusion*, *Lora*, *VAE*, *DiffusionModels*, *TextEncoders*) both work.
- **Port:** ComfyUI usually uses 8188. If that port is busy with something else, Swale picks the next free one.
- **Extra launch options:** added to ComfyUI's command line. `--lowvram` helps cards with 4-6 GB of memory, and `--cpu` forces the processor.

**Removing** AI Images (Add-ons → Remove):

- If you used **your own ComfyUI**, Swale only forgets which one to use. Your ComfyUI, your models and your pictures aren't touched.
- If Swale **downloaded its own ComfyUI**, that copy and its Python packages are deleted. Model files in Swale's AI Images *models* folder and your pictures are kept.

**Updates:** like every add-on, AI Images updates through **Settings → Components &amp; updates** or **Install add-on package…** with a *swale-addon-images-…zip* file. After an update, Swale starts the engine once and checks that ComfyUI answers with everything the tab needs. If a checkpoint is already set up, it also makes one tiny 64×64 test picture. If the check fails, the previous version is put back automatically.

Swale's PyTorch download (several GB) shows its progress live: which package, how many MB. pip's temporary files and cache stay inside Swale's own folder, not in a small system temp folder, and Swale checks for free space first.
