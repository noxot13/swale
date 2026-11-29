---
title: AI Images - hires, image to image, inpainting, viewer
order: 124
summary: Bigger pictures, changing a picture you have, painting over a part, the viewer
---
# More: hires, image to image, inpainting, viewer {#ai-images-more}

## Hires pass: bigger, sharper pictures {#ai-images-hires}

Tick **Make a bigger, sharper version (hires pass)** in the **Hires pass** card. After the picture is made, Swale enlarges it and lets the model go over it once more, which adds fine detail. It's off unless you turn it on, and works with every model type.

- **Scale:** how much bigger. 1.5 is a good start (832 × 1216 becomes 1248 × 1824). The line under the settings shows the final size.
- **Strength (denoise):** how much the second pass may change the picture. 0.3-0.45 adds detail and keeps everything in place; higher values change more.
- **Steps:** steps for the second pass. Each model type remembers its own (checkpoints 15, Krea 2 / Flux 8, Anima 6).
- **Upscale model (optional):** a file from ComfyUI's *models/upscale_models* folder, for example *4x-UltraSharp*. It enlarges more crisply than a plain resize. **None - plain resize** works without any extra file.
- **Resize method:** how the plain resize is done. *lanczos* is the sharpest.
- **Also save the picture from before the hires pass:** keeps the smaller first picture too. It's saved next to the big one with *_base* at the end of its name.

The hires pass needs more graphics memory and time. If you run out of memory, try a smaller scale.

## Image to image: start from a picture you have {#ai-images-img2img}

In the **Start from a picture** card, set **Start from** to **A picture (image to image)**. Then press **Choose picture…** to pick a file, or select one of your results and press **Use selected result** (right-click a result → **Use as starting picture** does the same).

- **Change strength (denoise):** 0.3-0.5 stays close to your picture, 0.6-0.8 changes more, 1.0 ignores it. The prompt still matters, so describe what should be in the picture.
- The new picture has the same size as your picture (the **Size** setting isn't used). Pictures bigger than 2048 pixels on a side are shrunk to fit first.
- Works with every model type.

## Inpainting: change only one part {#ai-images-inpaint}

Set **Start from** to **A picture, only a painted area (inpainting)**, choose the picture, then press **Paint area…**.

- Paint over the part you want made again with the left mouse button. The painted part shows in Swale's teal colour.
- **Brush size** changes how big the brush is. **Eraser** (or the right mouse button) removes paint, and **Clear** removes all of it.
- Press **Use this area**. Only the painted part is made again, and the rest of the picture stays exactly as it was.
- **Change strength (denoise):** 0.75-1.0 to put something new there, 0.4-0.6 to just fix it up. Describe the painted part in the prompt.
- **Blend edge:** grows the painted area a little so the new part blends in. 8 px suits most pictures.
- Works with every model type: normal checkpoints, Krea 2 / Flux and Anima.

To go back to making new pictures, set **Start from** to **Nothing (a new picture)**.

## The viewer {#ai-images-viewer}

Double-click a picture in **Results** to open it in Swale's own viewer.

- **Zoom:** **+** and **−**, **Fit**, **100%**, or [[Ctrl]] + mouse wheel. The keys **+**, **-**, **0** (fit) and **1** (100%) work too.
- **Previous / Next** (or the [[←]] and [[→]] keys) step through your results.
- The side panel shows the picture's prompt, negative prompt, seed, model and every setting.
- **Reuse settings** puts that prompt, seed and all the settings back into the form, so you can make it again or change one thing.
- **Use as starting picture** starts image to image from it.
- **Open in other app** opens it in your computer's usual picture program, and **Open its folder** shows the file.

## Reuse settings, even later {#ai-images-reuse}

Every picture Swale makes keeps its prompt, seed and settings **inside the picture file**. So even after you clear the Results list, or move or rename the file, **Load settings from a picture…** (in the Results card) puts them back into the form. Pictures made with older versions of the add-on don't carry them.
