---
title: AI Images - settings
order: 123
summary: Every setting explained, plus troubleshooting
---
# Every setting, explained {#ai-images-settings}

- **Size:** the picture's width × height in pixels. Pick a preset or type your own (multiples of 8). Bigger is slower and needs more graphics memory. SDXL, Pony, Illustrious and Krea 2 are made for about 1 megapixel (for example 832 × 1216 or 1024 × 1024). SD 1.5 is made for 512 × 512 or 512 × 768.
- **Steps:** how many refining passes. More is slower; past about 30 it rarely gets better. Turbo models (Anima Turbo, Krea 2 Turbo) need only 8-10. Krea 2 / Flux start at 24, checkpoints at 28.
- **CFG (prompt strength):** how strictly the picture follows your prompt. Use 5-7 for checkpoints and 1 for Krea 2, Flux and Anima Turbo. Too high looks harsh and over-saturated. At 1 the negative prompt does nothing.
- **Sampler / Scheduler:** the method used for each step. Each model type starts with what suits it. *dpmpp_2m* + *karras* (checkpoints) and *euler* + *simple* (Krea 2, Anima) are safe picks.
- **Seed:** the starting noise. The same seed with the same settings makes the same picture, which is handy for small tweaks. **New random seed each time** is on by default. **Use last seed** fills in the seed of the newest picture.
- **Batch size:** pictures made together in one go. Faster per picture, but uses more graphics memory.
- **Runs:** how many times to generate in a row. With a random seed, each run gets a new one; with a fixed seed, they count up (seed, seed+1, …).
- **LoRAs:** small add-on files that steer the model toward a style, character or concept. Tick a LoRA and set its **strength** (1.0 = as made, 0.6-0.8 = gentler). Use LoRAs made for the same base model, and add their trigger words to your prompt yourself.
- **Reset to this model type's defaults:** puts steps, CFG, sampler, size, negative prompt and the other settings back to the recommended values. Your model file stays picked. The recommended values are: **Checkpoint** 28 steps, CFG 6, *dpmpp_2m* + *karras*, 832 × 1216; **Krea 2 / Flux** 24 steps, CFG 1, Flux guidance 3.5, *euler* + *simple*, 832 × 1216; **Anima (Turbo)** 10 steps, CFG 1, *euler* + *simple*. New defaults never replace a value you changed yourself - press this button to get them.
- **Presets:** **Save…** stores the model type, files, LoRAs, prompts, every setting and the hires pass under a name. Pick it again from the list to load it.

# Troubleshooting {#ai-images-troubleshooting}

- **"…is missing" note:** a model type needs a file you don't have (for example Anima's text encoder). The note names the file and links to it, and tells you the exact folder. Download it, put it there, and press **Refresh lists**. **Download it for me** does it for you, but only when you press it.
- **"This file has no text encoder (CLIP) inside":** you picked a model-only file under **Checkpoint**. Use **Switch to Anima** / **Diffusion model**.
- **Out of memory:** try a smaller size, batch size 1, fewer LoRAs or a smaller hires scale, or add `--lowvram` under **Change ComfyUI… → Advanced → Extra launch options**.
- **The engine doesn't start:** open **Show ComfyUI log** at the bottom of the tab. The yellow note also explains the usual causes in plain words:
  - *No PyTorch:* the ComfyUI's Python was never fully set up. Start that ComfyUI once the way you normally do, or let Swale download its own.
  - *Missing package:* update your ComfyUI's requirements (`pip install -r requirements.txt` in its folder, with its Python).
  - *Graphics driver too old:* update it, or add `--cpu`.
- **Port busy:** Swale picks the next free port automatically. If a ComfyUI you started is already using the port, Swale offers to use it.
- **"Too old for Krea 2":** update ComfyUI (for example in Stability Matrix, or `git pull` in its folder).
- **Pictures look washed out (Checkpoint):** pick a VAE file, such as *sdxl_vae*, instead of the built-in one.
- **Weird or broken pictures:** check that the LoRAs match the base model (SDXL / Pony / Illustrious LoRAs don't work on SD 1.5) and that the size suits the model.
- **Where's ComfyUI's own editor?** Click **Open ComfyUI in browser** while the engine runs.

## Live preview {#ai-images-live-preview}

**Live preview while it works** (under Generate) shows a small, rough picture of each step, so you can cancel early if it's going wrong. It uses ComfyUI's `--preview-method auto`, so switching it on takes effect the next time the image engine starts. With your own ComfyUI, previews only show if it isn't started with a different preview method.
