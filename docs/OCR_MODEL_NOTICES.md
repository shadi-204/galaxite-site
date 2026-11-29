# OCR and Arabic lettering model notices

This document records the current optional provider choices for the temporary
reader pipeline. It is not a blanket license clearance for future models.

## LaMa ONNX inpainting

- Candidate repository: https://huggingface.co/sapienkit/LaMa-ONNX
- File: `lama_fp32.onnx` (approximately 208 MB)
- Model SHA-256 documented by the model card:
  `1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6`
- Declared license: Apache License 2.0
- Provenance: original LaMa (advimman/lama), ONNX export based on Carve/LaMa-ONNX
- Training data attribution requested by the model card: Places2 dataset (CC-BY 4.0)

Do not commit model weights to this repository. Download only to a private worker
model directory, verify the checksum, and preserve the Apache-2.0 and Places2
attribution notices if the model is redistributed. The provider expects the
documented 512x512 image/mask input tensors and 0..255 RGB output.

## Arabic font for temporary typesetting

The suggested system font is Noto Sans Arabic from the operating system's
`fonts-noto-core` package. Noto fonts are distributed under the SIL Open Font
License (OFL). The font is installed on the worker host; no font file is committed
to this repository. Keep the font's OFL notice available if the font is bundled
or redistributed with a future worker image.

## Excluded components

The KOMA Studio repository's application code is MIT, but its own third-party
notices identify additional dependencies and models with separate licenses,
including GPL-3.0 Comic Text Detector assets and some non-commercial Pororo
checkpoints. Galaxite does not vendor or bundle KOMA Studio. Review every model
card and upstream license independently before adding any new detector,
recognizer, translator, inpainting model, or font.

## Operational restrictions

- Model files are not fetched by GitHub Actions.
- No model weights or fonts are stored in Supabase Storage or the public website.
- The selected provider is opt-in and is not connected to the reader yet.
- All processed pages remain review-required; no automatic publication is enabled.


## Speech-bubble segmentation

- Model: [BubblePop](https://github.com/letmutex/bubble-pop), MobileNetV3-Small U-Net
- Reference ONNX export: [xulihang/speech-balloon-segmentation](https://github.com/xulihang/speech-balloon-segmentation), `models/model_fp16.onnx`
- Reference model file size: 1,904,999 bytes (about 1.82 MiB)
- Declared model license: Apache License 2.0 (`LICENSE.bubble-pop`)
- The reference segmentation implementation is also Apache-2.0.
- Model input: grayscale NHWC `[1,1024,768,1]`, float16, normalized with mean 0.449 and standard deviation 0.226
- Model output: `[1,1024,768,3]` logits for mask, boundary, and confidence
- Known upstream limitations: transparent bubbles and thin/long tails may be missed

Galaxite's adapter uses the mask and confidence channels to match OCR regions to
bubble interiors, then derives a rectangle fully contained by the detected
interior. Multiple OCR lines assigned to one bubble are typeset as one Arabic
block. OCR regions that cannot be matched to a bubble are rejected rather than
given a guessed box. This model has not yet been run against real Galaxite pages;
the reference weights are not downloaded or committed.
