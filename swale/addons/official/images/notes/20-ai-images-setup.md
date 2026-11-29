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
  - **Intel Arc:** PyTorch for XPU
  - **No supported card:** the processor (CPU). This works, but takes minutes per picture.
  - **AMD on Windows:** PyTorch has no official AMD build for Windows yet, so Swale would install the CPU version. For your Radeon card, install ComfyUI with AMD support (ComfyUI Desktop or Stability Matrix) and choose **Use the ComfyUI Swale found** instead.

  That's about 2-6 GB, depending on the card. **PyTorch and ComfyUI are never part of Swale itself**, so Swale's own download stays small. Models are never downloaded. Put your model files in *models* in Swale's AI Images folder (the tab shows the exact path), or add your existing models folder under **Advanced → Extra models folder**.

**Advanced** (in the same window, or later with **Change ComfyUI…**):

- **Extra models folder:** another folder to take models from, such as Stability Matrix's *Data/Models* or a second drive. ComfyUI's folder names (*checkpoints*, *loras*, *vae*, …) and Stability Matrix's (*StableDiffusion*, *Lora*, *VAE*, *DiffusionModels*, *TextEncoders*) both work.
- **Port:** ComfyUI usually uses 8188. If that port is busy with something else, Swale picks the next free one.
- **Extra launch options:** added to ComfyUI's command line. `--lowvram` helps cards with 4-6 GB of memory, and `--cpu` forces the processor.

**Removing** AI Images (Add-ons → Remove):

- If you used **your own ComfyUI**, Swale only forgets which one to use. Your ComfyUI, your models and your pictures aren't touched.
- If Swale **downloaded its own ComfyUI**, that copy and its Python packages are deleted. Model files in Swale's AI Images *models* folder and your pictures are kept.

**Updates:** like every add-on, AI Images updates through **Settings → Components &amp; updates** or **Install add-on package…** with a *swale-addon-images-…zip* file. After an update, Swale starts the engine once and checks that ComfyUI answers with everything the tab needs. If a checkpoint is already set up, it also makes one tiny 64×64 test picture. If the check fails, the previous version is put back automatically.
