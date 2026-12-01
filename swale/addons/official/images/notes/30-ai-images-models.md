---
title: AI Images - models
order: 122
summary: Model types, which files go where
---
# Models and where the files go {#ai-images-models}

Model files are big (*.safetensors*, 2-12 GB each). Get them from the model's page, for example on Civitai or Hugging Face, and put them in your ComfyUI's **models** folder:

| Kind | Folder | Used by |
|---|---|---|
| Checkpoints (all-in-one) | *models/checkpoints* | Checkpoint |
| Diffusion models (model only) | *models/diffusion_models* | Diffusion model, Anima |
| Text encoders | *models/text_encoders* | Diffusion model, Anima |
| VAE | *models/vae* | all (optional for Checkpoint) |
| LoRAs | *models/loras* | all |
| Upscale models (optional) | *models/upscale_models* | the hires pass |

With Stability Matrix, these are its shared *Data/Models* folders (*StableDiffusion*, *DiffusionModels*, *TextEncoders*, *VAE*, *Lora*). After adding files, press **Refresh lists**. You don't need to restart anything.

Where those folders are on your computer:

- **Swale's own ComfyUI:** <!-- linux -->*~/.local/share/swale/ai-images/models/…*<!-- /linux --><!-- windows -->*%LOCALAPPDATA%\swale\ai-images\models\…*<!-- /windows --> (kept when you remove the add-on, so your models survive a reinstall).
- **Your own ComfyUI:** its *models* folder (ComfyUI Desktop: the base folder you chose when installing it). An extra models folder set in **Change ComfyUI…** is used too.
- *.gguf* model files (compressed Flux / Krea) go in *diffusion_models* and need the **ComfyUI-GGUF** custom node (<https://github.com/city96/ComfyUI-GGUF>); Swale lists them once that node is installed.

The lists show only the files that fit each box (judged by the file name - a VAE doesn't show up as a text encoder). Tick **Show all files** under the lists to see everything in the folder.

## Get models {#ai-images-get-models}

**Get models…** (under the model lists) downloads models for you - only when you press Download:

- **From a link:** paste a model page from **Civitai** (*civitai.com* or *civitai.red*) or **Hugging Face**, or a direct link to a *.safetensors* / *.gguf* file, and press **Look up**. Swale shows the files, picks the right folder (you can change it) and ticks the **text encoder / VAE** the model needs that you don't have yet (Krea 2, Flux, Anima). After downloading, the model is picked in the tab with sensible settings.
- **Starter models:** a short list of good models by **graphics memory** - *8 GB or less* (also built-in graphics or processor only: SD 1.5 models, Anima Turbo), *8-12 GB* (SDXL / Pony / Illustrious, **Krea 2 Turbo FP8**, **Flux Schnell GGUF**) and *16 GB or more* (full Krea 2, Flux Dev FP8, NoobAI). Swale reads your card's memory and opens the right list; pick another size to see the rest. The list comes from Swale's signed online list, so new models can be added without a new Swale.
- **Download missing files:** when Generate finds files missing, the yellow note offers **Download all for me** for the ones Swale knows (text encoders, VAEs, starter models).

### Keys for mature (NSFW) and gated models {#ai-images-keys}

- **Civitai:** mature models (and some early-access ones) need you signed in. Make an API key on Civitai (**Account settings → API keys → Add API key**) and paste it in **Get models → Keys**. You must also allow mature content in your Civitai account settings. *civitai.red* links work the same way.
- **Hugging Face:** gated models (Flux Dev, some others) need you to accept their terms on the model page, then a **Read** token (**Settings → Access Tokens**) in **Get models → Keys**.
- Keys are stored only on this computer (*keys.json* in the add-on's folder, readable only by you), and each is only sent to its own site - never along to another server. **Forget keys** removes them.

## Prediction (eps / v-prediction) {#ai-images-prediction}

Most checkpoints predict *noise* (**eps**). Some - NoobAI *v-pred*, a few Illustrious and SD 2 models - predict **v**. Used the wrong way, pictures come out grey, washed out or burnt. **Prediction** on the Checkpoint page sets it; **Auto** reads the file name (*…vpred…* / *…v-pred…* → v-prediction, *…zsnr…* → with zero terminal SNR). Pick it by hand when the name doesn't say.

## Checkpoint (SDXL / Pony / Illustrious / SD 1.5) {#ai-images-checkpoint}

One file holds everything (the model, the text encoder and the VAE). Most models on Civitai are this kind.

- **VAE:** *Built into the checkpoint* is right almost always. Pick a VAE file (for example *sdxl_vae.safetensors*) only if colours look washed out.
- **CLIP skip:** **-2** for Pony and Illustrious (what they were trained with). **-1** (no skip) for plain SDXL and most SD 1.5 models.
- **Starting settings:** 28 steps, CFG 6, *dpmpp_2m* + *karras*, 832 × 1216, and a common negative prompt.
- **Pony tip:** start the prompt with `score_9, score_8_up, score_7_up` for sharper results - **Snippets ▾** on the Prompt card adds it (and other ready-made pieces) for you.

## Diffusion model (Krea 2 / Flux) {#ai-images-diffusion}

The image model alone, plus a separate **text encoder** and **VAE**:

- **Krea 2:** model in *diffusion_models*, text encoder **qwen3vl_4b_fp8_scaled.safetensors** (about 5.2 GB, *text_encoders*, type **krea2**), VAE **qwen_image_vae.safetensors** (*vae*). Starting settings: 24 steps, CFG 1, *euler* + *simple*, 832 × 1216, empty negative prompt (for a Turbo version, 8 steps is enough).
  - Text encoder: <https://huggingface.co/Comfy-Org/Krea-2/resolve/main/text_encoders/qwen3vl_4b_fp8_scaled.safetensors>
- **Flux:** text encoder **clip_l** plus a **second text encoder** **t5xxl** (type **flux**), VAE **ae**. Keep CFG at 1 and use **Flux guidance** (3.5 is typical) instead.
- **Weight type:** leave it on *default*. *fp8* saves graphics memory at a small quality cost.
- Krea 2 needs a recent ComfyUI (one that has the *krea2* text encoder type). The tab tells you if yours is too old.

## Anima {#ai-images-anima}

CircleStone Labs' anime and illustration model. It isn't an all-in-one checkpoint: the file holds only the image model. It needs:

- **Text encoder:** **qwen_3_06b_base.safetensors** (about 1.2 GB) in *models/text_encoders*.
  <https://huggingface.co/circlestone-labs/Anima/resolve/main/split_files/text_encoders/qwen_3_06b_base.safetensors>
- **VAE:** **qwen_image_vae.safetensors** in *models/vae*.
  <https://huggingface.co/circlestone-labs/Anima/resolve/main/split_files/vae/qwen_image_vae.safetensors>
- There's no CLIP skip for Anima. LoRAs must be Anima LoRAs.
- **Starting settings (Turbo):** 10 steps, CFG 1, *euler* + *simple*, 832 × 1216, empty negative prompt. **Base / Aesthetic** versions: 30-50 steps, CFG 4-6 (*er_sde* is a good sampler), and a negative prompt.
- An Anima file sitting in *models/checkpoints* is listed too, marked *(in checkpoints)*. Swale loads only its model part.

## Wrong model type? {#ai-images-wrong-type}

Swale checks the file you pick. If you choose an Anima file, or a model-only file, under **Checkpoint**, a yellow note explains the problem and offers **Switch to Anima** (or **Switch to Diffusion model**) with the same file. It also catches the opposite case: an all-in-one checkpoint picked under Diffusion model.
