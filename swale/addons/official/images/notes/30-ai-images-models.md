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

## Checkpoint (SDXL / Pony / Illustrious / SD 1.5) {#ai-images-checkpoint}

One file holds everything (the model, the text encoder and the VAE). Most models on Civitai are this kind.

- **VAE:** *Built into the checkpoint* is right almost always. Pick a VAE file (for example *sdxl_vae.safetensors*) only if colours look washed out.
- **CLIP skip:** **-2** for Pony and Illustrious (what they were trained with). **-1** (no skip) for plain SDXL and most SD 1.5 models.
- **Starting settings:** 28 steps, CFG 6, *dpmpp_2m* + *karras*, 832 × 1216, and a common negative prompt.
- **Pony tip:** start the prompt with `score_9, score_8_up, score_7_up` for sharper results.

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
