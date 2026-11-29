---
title: AI Images
order: 120
summary: Make pictures from text with ComfyUI (add-on)
---
# AI Images {#ai-images}

Describe a picture, pick a model, press **Generate**. Everything runs on your own computer with **ComfyUI**, the free program that does the actual work. Swale gives it a simple tab: plain settings, a progress bar, **Cancel**, and a gallery of your results.

- **Model types:** **Checkpoint** (SDXL, Pony, Illustrious, SD 1.5), **Diffusion model** (Krea 2, Flux) and **Anima**. Each type remembers its own settings.
- **LoRAs:** up to four, each with its own strength.
- **Presets** save everything, and the gallery can load the settings and seed of any picture back in.
- **Bigger, sharper pictures** with the optional **hires pass**, **image to image** (start from a picture you have), **inpainting** (paint over one part and only that part is made again) and a **built-in viewer**. See [More: hires, image to image, inpainting, viewer](#ai-images-more).
- **Nothing is downloaded behind your back.** If a model type needs a file you don't have, the tab tells you which file, what it's for, where it goes and where to get it. It only downloads that file if you press **Download it for me**.

## The image engine (ComfyUI) {#ai-images-engine}

- **Start image engine (ComfyUI)** starts ComfyUI in the background. The button then reads **Stop image engine (ComfyUI)**, which stops it and frees your graphics card's memory.
- The status line next to the button shows **Starting…**, then **Running · graphics memory in use 3.1 of 8.0 GB · port 8188**, or **Stopped**.
- **Generate starts the engine by itself** when it's stopped (the button shows *Starting…* while that happens). After that it keeps running until you press **Stop** or close Swale, so the next picture starts right away.
- **Closing Swale always stops the ComfyUI that Swale started**, even if Swale crashes. Nothing is left running in the background.
- **Already running ComfyUI yourself?** If a ComfyUI is already answering on its port, Swale asks whether to **use it**. Swale never stops a ComfyUI you started. **Stop** then only disconnects, and closing Swale leaves it running.
- **Open ComfyUI in browser** opens ComfyUI's own node editor, for anything this tab doesn't cover.
- **Change ComfyUI…** switches to another ComfyUI folder, adds an extra models folder, changes the port or adds launch options such as `--lowvram`.

## Generating {#ai-images-generate}

1. Pick a **Model type** and the model file. The lists are read from ComfyUI's model folders. Press **Refresh lists** after you add files.
2. Write the **Prompt**. The **Negative prompt** lists what you don't want; it only has an effect when **CFG** is above 1.
3. Press **Generate** (or [[Ctrl+Enter]]). The progress bar shows loading, then *Step 5 of 28*. **Cancel** stops the current picture and drops the rest of the queue.
4. Pictures are saved to **Save pictures to** (by default *Pictures/Swale AI Images*). They're named *Swale_date-time_seed.png* (you can change the start of the name) and never overwrite anything. ComfyUI keeps its own copy only in its temporary folder.
5. **Results:** double-click a picture to look at it in Swale's own viewer. Right-click it to **Open in other app** (your usual picture program), open its folder, **Reuse settings** (model, prompt, settings and that seed), start a new picture from it, copy the seed, or remove it from the list. The files themselves are never deleted.

**On a wide window** the tab shows two columns: the model and settings on the left, the prompt, Generate and your results on the right. On a normal window everything is in one column. Every setting looks the same for every model type: its name on top, the box below, and a short explanation under it.
