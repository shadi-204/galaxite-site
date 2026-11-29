"""Optional local providers for ephemeral Arabic page processing.

LaMa is supplied as an ONNX Runtime session by the worker deployment; model
weights are not downloaded or bundled by this module. Pillow's RAQM layout is
required for correct Arabic shaping and bidirectional text.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, features

MODEL_SIZE = 512
MAX_PATCH_SIDE = 1024


class ProviderConfigurationError(RuntimeError):
    """A required local runtime/model/font is not configured."""


def create_lama_session(model_path: str | Path, *, providers: list[str] | None = None):
    """Create an ONNX Runtime session without downloading model weights."""
    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise ProviderConfigurationError(
            "onnxruntime is required for the LaMa inpainting provider."
        ) from exc
    path = Path(model_path)
    if not path.is_file():
        raise ProviderConfigurationError("LaMa ONNX model file was not found.")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    return ort.InferenceSession(
        str(path), sess_options=options,
        providers=providers or ["CPUExecutionProvider"],
    )


def _polygon(region: dict[str, Any]) -> list[tuple[float, float]]:
    raw = region.get("polygon")
    if not isinstance(raw, list) or len(raw) < 3:
        raise ValueError("OCR region has no valid polygon.")
    points = []
    for point in raw:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            raise ValueError("OCR polygon contains an invalid point.")
        x, y = float(point[0]), float(point[1])
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("OCR polygon contains non-finite coordinates.")
        points.append((x, y))
    return points


class LaMaONNXInpaintingProvider:
    """Mask OCR polygons and inpaint only those pixels with a loaded LaMa model.

    The fixed 512x512 model sees a square crop around each text region. The
    reconstructed crop is composited through the dilated mask only, so pixels
    outside the mask remain byte-for-byte unchanged before final image encoding.
    """

    def __init__(self, session: Any, *, margin: int = 96, dilation: int = 7):
        if margin < 16 or margin > 384:
            raise ValueError("margin must be between 16 and 384 pixels.")
        if dilation < 1 or dilation > 31 or dilation % 2 == 0:
            raise ValueError("dilation must be an odd number between 1 and 31.")
        self.session = session
        self.margin = margin
        self.dilation = dilation

    def _infer(self, patch: Image.Image, mask: Image.Image) -> Image.Image:
        try:
            import numpy as np
        except ImportError as exc:
            raise ProviderConfigurationError("numpy is required for LaMa inference.") from exc

        inputs = {item.name: item for item in self.session.get_inputs()}
        if "image" not in inputs or "mask" not in inputs:
            raise ProviderConfigurationError(
                "LaMa model inputs must be named 'image' and 'mask'."
            )
        image_array = np.asarray(patch.convert("RGB").resize(
            (MODEL_SIZE, MODEL_SIZE), Image.Resampling.BICUBIC
        ), dtype=np.float32) / 255.0
        mask_array = np.asarray(mask.convert("L").resize(
            (MODEL_SIZE, MODEL_SIZE), Image.Resampling.NEAREST
        ), dtype=np.float32) / 255.0
        # LaMa expects the erased pixels to be zeroed in the image tensor.
        image_array[mask_array > 0.5] = 0.0
        feed = {
            inputs["image"].name: np.transpose(image_array, (2, 0, 1))[None, ...],
            inputs["mask"].name: mask_array[None, None, ...],
        }
        try:
            outputs = self.session.run(None, feed)
            raw = np.asarray(outputs[0], dtype=np.float32)
        except Exception as exc:
            raise ProviderConfigurationError("LaMa ONNX inference failed.") from exc
        if tuple(raw.shape) != (1, 3, MODEL_SIZE, MODEL_SIZE):
            raise ProviderConfigurationError(
                "LaMa output must have shape [1, 3, 512, 512]."
            )
        if not np.isfinite(raw).all():
            raise ProviderConfigurationError("LaMa returned non-finite pixels.")
        restored = raw[0].transpose(1, 2, 0)
        # The selected Apache-2.0 LaMa ONNX export returns RGB in 0..255.
        restored = np.clip(restored, 0.0, 255.0).round().astype("uint8")
        return Image.fromarray(restored, mode="RGB").resize(
            patch.size, Image.Resampling.BICUBIC
        )

    def remove_text(
        self, image_path: Path, regions: list[dict[str, Any]], output_path: Path
    ) -> None:
        with Image.open(image_path) as opened:
            original = opened.convert("RGB")
        working = original.copy()
        width, height = working.size

        for region in regions:
            points = _polygon(region)
            if any(x < 0 or y < 0 or x > width or y > height for x, y in points):
                raise ValueError("OCR polygon is outside the source image.")
            left = min(point[0] for point in points)
            top = min(point[1] for point in points)
            right = max(point[0] for point in points)
            bottom = max(point[1] for point in points)
            region_span = max(right - left, bottom - top)
            if region_span > MAX_PATCH_SIDE:
                raise ValueError("OCR text region is too large for the configured LaMa crop.")
            side = int(math.ceil(region_span + 2 * self.margin))
            side = max(64, min(side, MAX_PATCH_SIDE))
            center_x, center_y = (left + right) / 2, (top + bottom) / 2
            crop_left = int(round(center_x - side / 2))
            crop_top = int(round(center_y - side / 2))

            # Pad edge crops with white; only masked pixels are ever composited.
            patch = Image.new("RGB", (side, side), "white")
            source_left, source_top = max(0, crop_left), max(0, crop_top)
            source_right, source_bottom = min(width, crop_left + side), min(height, crop_top + side)
            if source_right <= source_left or source_bottom <= source_top:
                raise ValueError("OCR polygon does not intersect the image.")
            patch.paste(
                working.crop((source_left, source_top, source_right, source_bottom)),
                (source_left - crop_left, source_top - crop_top),
            )

            mask = Image.new("L", (side, side), 0)
            draw = ImageDraw.Draw(mask)
            local_points = [(x - crop_left, y - crop_top) for x, y in points]
            draw.polygon(local_points, fill=255)
            if self.dilation > 1:
                mask = mask.filter(ImageFilter.MaxFilter(self.dilation))
            restored = self._infer(patch, mask)

            # Crop away padding and composite only inside the mask on the original.
            valid_mask = Image.new("L", (width, height), 0)
            valid_mask.paste(mask, (crop_left, crop_top))
            valid_restored = Image.new("RGB", (width, height), "white")
            valid_restored.paste(restored, (crop_left, crop_top))
            working = Image.composite(valid_restored, working, valid_mask)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        working.save(output_path, format="WEBP", quality=95, method=4)



def create_bubble_session(model_path: str | Path, *, providers: list[str] | None = None):
    """Load the small Apache-2.0 BubblePop ONNX model from a local file."""
    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise ProviderConfigurationError(
            "onnxruntime is required for BubblePop speech-bubble segmentation."
        ) from exc
    path = Path(model_path)
    if not path.is_file():
        raise ProviderConfigurationError("BubblePop ONNX model file was not found.")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    return ort.InferenceSession(
        str(path),
        sess_options=options,
        providers=providers or ["CPUExecutionProvider"],
    )


class BubblePopArabicLetteringProvider:
    """Find bubble interiors with BubblePop and typeset one Arabic block per bubble.

    The model is local-only. OCR text regions that cannot be matched confidently
    to a segmented bubble fail closed instead of receiving an expanded OCR-box
    guess. Multiple OCR lines in one bubble are combined into one RTL block.
    """

    MODEL_HEIGHT = 1024
    MODEL_WIDTH = 768
    NORM_MEAN = 0.449
    NORM_STD = 0.226

    def __init__(
        self,
        session: Any,
        lettering_provider: PillowArabicLetteringProvider,
        *,
        min_score: float = 0.65,
        min_text_overlap: float = 0.20,
        shrink_px: int = 3,
    ):
        if not math.isfinite(min_score) or not 0 <= min_score <= 1:
            raise ValueError("BubblePop min_score must be between 0 and 1.")
        if not math.isfinite(min_text_overlap) or not 0 < min_text_overlap <= 1:
            raise ValueError("BubblePop min_text_overlap must be between 0 and 1.")
        if not isinstance(shrink_px, int) or not 0 <= shrink_px <= 12:
            raise ValueError("BubblePop shrink_px must be an integer from 0 to 12.")
        try:
            import numpy as np
        except ImportError as exc:
            raise ProviderConfigurationError(
                "NumPy is required for BubblePop speech-bubble segmentation."
            ) from exc
        inputs = session.get_inputs()
        if len(inputs) != 1:
            raise ProviderConfigurationError("BubblePop must expose exactly one input.")
        meta = inputs[0]
        shape = list(meta.shape)
        self.nhwc = len(shape) == 4 and shape[-1] == 1
        if not self.nhwc and not (len(shape) == 4 and shape[1] == 1):
            raise ProviderConfigurationError("BubblePop input must be single-channel NCHW or NHWC.")
        if "float16" in meta.type:
            self.input_dtype = np.float16
        elif "float" in meta.type:
            self.input_dtype = np.float32
        else:
            raise ProviderConfigurationError("BubblePop input must use float16 or float32.")
        self.session = session
        self.input_name = meta.name
        self.lettering_provider = lettering_provider
        self.min_score = min_score
        self.min_text_overlap = min_text_overlap
        self.shrink_px = shrink_px

    @staticmethod
    def _fill_holes(mask: np.ndarray, cv2, np) -> np.ndarray:
        padded = cv2.copyMakeBorder(
            mask, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0
        )
        flooded = padded.copy()
        flood_mask = np.zeros(
            (flooded.shape[0] + 2, flooded.shape[1] + 2), dtype=np.uint8
        )
        cv2.floodFill(flooded, flood_mask, (0, 0), 255)
        return cv2.bitwise_or(
            padded, cv2.bitwise_not(flooded)
        )[1:-1, 1:-1]

    def _predict_planes(self, image_path: Path, cv2, np):
        with Image.open(image_path) as opened:
            rgb = np.asarray(opened.convert("RGB"), dtype=np.uint8)
        height, width = rgb.shape[:2]
        if width < 1 or height < 1:
            raise ValueError("BubblePop received an empty image.")
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        scale = min(self.MODEL_WIDTH / width, self.MODEL_HEIGHT / height)
        resized_width = max(1, round(width * scale))
        resized_height = max(1, round(height * scale))
        pad_x = (self.MODEL_WIDTH - resized_width) // 2
        pad_y = (self.MODEL_HEIGHT - resized_height) // 2

        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        interpolation = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
        resized = cv2.resize(
            gray, (resized_width, resized_height), interpolation=interpolation
        )
        canvas = np.full(
            (self.MODEL_HEIGHT, self.MODEL_WIDTH), 255, dtype=np.uint8
        )
        canvas[
            pad_y:pad_y + resized_height,
            pad_x:pad_x + resized_width,
        ] = resized
        normalized = (
            canvas.astype(np.float32) / 255.0 - self.NORM_MEAN
        ) / self.NORM_STD
        tensor = normalized[None, :, :, None] if self.nhwc else normalized[None, None]
        output = self.session.run(
            None, {self.input_name: tensor.astype(self.input_dtype)}
        )
        if not output:
            raise ProviderConfigurationError("BubblePop returned no output tensor.")
        logits = np.asarray(output[0], dtype=np.float32)
        if logits.shape == (1, self.MODEL_HEIGHT, self.MODEL_WIDTH, 3):
            logits = logits[0]
        elif logits.shape == (1, 3, self.MODEL_HEIGHT, self.MODEL_WIDTH):
            logits = np.transpose(logits[0], (1, 2, 0))
        else:
            raise ProviderConfigurationError("BubblePop returned an unsupported output shape.")
        if not np.isfinite(logits).all():
            raise ProviderConfigurationError("BubblePop returned non-finite logits.")
        logits = np.clip(logits, -80.0, 80.0)
        probabilities = 1.0 / (1.0 + np.exp(-logits))
        planes = []
        for channel in (0, 2):
            cropped = probabilities[
                pad_y:pad_y + resized_height,
                pad_x:pad_x + resized_width,
                channel,
            ]
            planes.append(
                cv2.resize(
                    cropped,
                    (width, height),
                    interpolation=cv2.INTER_LINEAR,
                )
            )
        return bgr, planes[0], planes[1]

    def _bubble_labels(self, mask_probability, confidence, cv2, np):
        binary = (mask_probability >= 0.50).astype(np.uint8) * 255
        count, labels, stats, _ = cv2.connectedComponentsWithStats(
            binary, connectivity=8
        )
        accepted = np.zeros(binary.shape, dtype=np.uint8)
        for label in range(1, count):
            area = int(stats[label, cv2.CC_STAT_AREA])
            if area < 60:
                continue
            region = labels == label
            score = float(
                (mask_probability[region].mean() + confidence[region].mean()) / 2.0
            )
            if score >= self.min_score:
                accepted[region] = 255

        accepted = self._fill_holes(accepted, cv2, np)
        if self.shrink_px:
            kernel_size = self.shrink_px * 2 + 1
            kernel = cv2.getStructuringElement(
                cv2.MORPH_ELLIPSE, (kernel_size, kernel_size)
            )
            accepted = cv2.erode(accepted, kernel)
        _, final_labels, final_stats, _ = cv2.connectedComponentsWithStats(
            (accepted > 0).astype(np.uint8), connectivity=8
        )
        return final_labels, final_stats

    @staticmethod
    def _region_box(region: dict[str, Any], width: int, height: int):
        points = _polygon(region)
        left = max(0, int(math.floor(min(x for x, _ in points))))
        top = max(0, int(math.floor(min(y for _, y in points))))
        right = min(width, int(math.ceil(max(x for x, _ in points))))
        bottom = min(height, int(math.ceil(max(y for _, y in points))))
        if right - left < 2 or bottom - top < 2:
            raise ValueError("OCR region is too small for bubble matching.")
        return left, top, right, bottom

    @staticmethod
    def _rect_sum(integral: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> int:
        return int(
            integral[y1, x1] - integral[y0, x1]
            - integral[y1, x0] + integral[y0, x0]
        )

    def _fit_inner_box(
        self,
        component: np.ndarray,
        component_bounds: tuple[int, int, int, int],
        text_bounds: tuple[int, int, int, int],
        cv2,
        np,
    ) -> list[int]:
        x0, y0, x1, y1 = text_bounds
        bx0, by0, bx1, by1 = component_bounds
        integral = cv2.integral(component.astype(np.uint8))

        # A small inward adjustment handles antialiased OCR polygons near the
        # balloon edge without ever expanding outside the segmented interior.
        initial = None
        for inset in range(0, 4):
            candidate = (x0 + inset, y0 + inset, x1 - inset, y1 - inset)
            cx0, cy0, cx1, cy1 = candidate
            if cx1 - cx0 < 12 or cy1 - cy0 < 12:
                break
            area = (cx1 - cx0) * (cy1 - cy0)
            if self._rect_sum(integral, cx0, cy0, cx1, cy1) == area:
                initial = candidate
                break
        if initial is None:
            raise ValueError("OCR text box is not safely inside a detected bubble.")

        x0, y0, x1, y1 = initial
        while True:
            height, width = y1 - y0, x1 - x0
            candidates = []
            if x0 > bx0 and self._rect_sum(integral, x0 - 1, y0, x1, y1) == (width + 1) * height:
                candidates.append((height, "left"))
            if x1 < bx1 and self._rect_sum(integral, x0, y0, x1 + 1, y1) == (width + 1) * height:
                candidates.append((height, "right"))
            if y0 > by0 and self._rect_sum(integral, x0, y0 - 1, x1, y1) == width * (height + 1):
                candidates.append((width, "top"))
            if y1 < by1 and self._rect_sum(integral, x0, y0, x1, y1 + 1) == width * (height + 1):
                candidates.append((width, "bottom"))
            if not candidates:
                break
            _, side = max(candidates, key=lambda item: item[0])
            if side == "left":
                x0 -= 1
            elif side == "right":
                x1 += 1
            elif side == "top":
                y0 -= 1
            else:
                y1 += 1

        if x1 - x0 < 12 or y1 - y0 < 12:
            raise ValueError("Detected bubble interior is too small for Arabic text.")
        return [x0, y0, x1, y1]

    def render(
        self, image_path: Path, regions: list[dict[str, Any]], output_path: Path
    ) -> None:
        try:
            import cv2
            import numpy as np
        except ImportError as exc:
            raise ProviderConfigurationError(
                "OpenCV and NumPy are required for BubblePop lettering boxes."
            ) from exc

        bgr, mask_probability, confidence = self._predict_planes(
            image_path, cv2, np
        )
        height, width = bgr.shape[:2]
        labels, stats = self._bubble_labels(
            mask_probability, confidence, cv2, np
        )
        grouped: dict[int, list[tuple[dict[str, Any], tuple[int, int, int, int]]]] = {}
        for region in regions:
            box = self._region_box(region, width, height)
            left, top, right, bottom = box
            crop = labels[top:bottom, left:right]
            overlaps = np.bincount(
                crop.reshape(-1), minlength=int(labels.max()) + 1
            )
            if overlaps.size:
                overlaps[0] = 0
            label = int(overlaps.argmax()) if overlaps.size else 0
            coverage = float(overlaps[label] / max(1, (right - left) * (bottom - top)))
            if label == 0 or coverage < self.min_text_overlap:
                raise ValueError(
                    "OCR region could not be matched confidently to a speech bubble."
                )
            grouped.setdefault(label, []).append((region, box))

        rendered_regions = []
        for label, members in grouped.items():
            members.sort(key=lambda item: (item[1][1], item[1][0]))
            union = (
                min(item[1][0] for item in members),
                min(item[1][1] for item in members),
                max(item[1][2] for item in members),
                max(item[1][3] for item in members),
            )
            x, y, w, h, area = (
                int(stats[label, cv2.CC_STAT_LEFT]),
                int(stats[label, cv2.CC_STAT_TOP]),
                int(stats[label, cv2.CC_STAT_WIDTH]),
                int(stats[label, cv2.CC_STAT_HEIGHT]),
                int(stats[label, cv2.CC_STAT_AREA]),
            )
            component = (labels == label).astype(np.uint8)
            lettering_box = self._fit_inner_box(
                component,
                (x, y, x + w, y + h),
                union,
                cv2,
                np,
            )
            text_lines = [
                str(item[0].get("translated_text", "")).strip()
                for item in members
            ]
            if any(not text for text in text_lines):
                raise ValueError("A detected bubble has an empty Arabic translation.")
            rendered_regions.append({
                "translated_text": "\n".join(text_lines),
                "lettering_box": lettering_box,
            })

        if not rendered_regions:
            raise ValueError("No speech bubbles matched the detected OCR regions.")
        self.lettering_provider.render(image_path, rendered_regions, output_path)


class PillowArabicLetteringProvider:
    """Render Arabic with Pillow/RAQM; no font or model is downloaded implicitly."""

    def __init__(
        self,
        font_path: str | Path,
        *,
        min_font_size: int = 12,
        max_font_size: int = 42,
        padding_ratio: float = 0.18,
    ):
        self.font_path = Path(font_path)
        if min_font_size < 1 or max_font_size < min_font_size:
            raise ValueError("Font sizes must be positive and max_font_size >= min_font_size.")
        if not math.isfinite(padding_ratio) or not 0 <= padding_ratio < 0.8:
            raise ValueError("padding_ratio must be finite and between 0 and 0.8.")
        self.min_font_size = min_font_size
        self.max_font_size = max_font_size
        self.padding_ratio = padding_ratio
        if not self.font_path.is_file():
            raise ProviderConfigurationError("Arabic font file was not found.")
        if not features.check("raqm"):
            raise ProviderConfigurationError(
                "Pillow was built without libraqm; Arabic shaping is not safe to use."
            )

    @staticmethod
    def _layout_box(region: dict[str, Any], image_size: tuple[int, int]) -> tuple[int, int, int, int]:
        width, height = image_size
        explicit = region.get("lettering_box")
        if explicit is not None:
            if not isinstance(explicit, (list, tuple)) or len(explicit) != 4:
                raise ValueError("Explicit lettering_box must contain four coordinates.")
            try:
                values = [float(value) for value in explicit]
            except (TypeError, ValueError) as exc:
                raise ValueError("Explicit lettering_box coordinates must be numeric.") from exc
            if not all(math.isfinite(value) for value in values):
                raise ValueError("Explicit lettering_box coordinates must be finite.")
            left, top, right, bottom = (int(value) for value in values)
            if left < 0 or top < 0 or right > width or bottom > height:
                raise ValueError("Explicit lettering_box is outside the source image.")
        else:
            points = _polygon(region)
            left = min(point[0] for point in points)
            top = min(point[1] for point in points)
            right = max(point[0] for point in points)
            bottom = max(point[1] for point in points)
            box_width, box_height = right - left, bottom - top
            pad_x, pad_y = box_width * 0.8, box_height * 1.5
            left, top = int(left - pad_x), int(top - pad_y)
            right, bottom = int(right + pad_x), int(bottom + pad_y)
        left, top = max(0, left), max(0, top)
        right, bottom = min(width, right), min(height, bottom)
        if right - left < 12 or bottom - top < 12:
            raise ValueError("Arabic lettering region is too small.")
        return left, top, right, bottom

    def _wrap(self, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
        probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        words = text.split()
        if not words:
            raise ValueError("Arabic translation is empty.")
        lines: list[str] = []
        current = words[0]
        for word in words[1:]:
            candidate = current + " " + word
            if probe.textlength(candidate, font=font, direction="rtl") <= max_width:
                current = candidate
            else:
                if probe.textlength(current, font=font, direction="rtl") > max_width:
                    raise ValueError("Arabic word is wider than the lettering region.")
                lines.append(current)
                current = word
        if probe.textlength(current, font=font, direction="rtl") > max_width:
            raise ValueError("Arabic word is wider than the lettering region.")
        lines.append(current)
        return lines

    def render(
        self, image_path: Path, regions: list[dict[str, Any]], output_path: Path
    ) -> None:
        with Image.open(image_path) as opened:
            image = opened.convert("RGB")
        draw = ImageDraw.Draw(image)

        for region in regions:
            text = str(region.get("translated_text", "")).strip()
            if not text:
                raise ValueError("A translated region has no Arabic text.")
            left, top, right, bottom = self._layout_box(region, image.size)
            box_width, box_height = right - left, bottom - top
            inner_width = max(1, int(box_width * (1 - self.padding_ratio)))
            inner_height = max(1, int(box_height * (1 - self.padding_ratio)))
            selected = None

            for size in range(self.max_font_size, self.min_font_size - 1, -1):
                font = ImageFont.truetype(
                    str(self.font_path), size,
                    layout_engine=ImageFont.Layout.RAQM,
                )
                try:
                    lines = self._wrap(text, font, inner_width)
                except ValueError:
                    # A word may fit at a smaller font size; keep searching.
                    continue
                line_height = max(font.getbbox(line, direction="rtl")[3] -
                                  font.getbbox(line, direction="rtl")[1] for line in lines)
                spacing = max(1, size // 5)
                total_height = len(lines) * line_height + (len(lines) - 1) * spacing
                if total_height <= inner_height:
                    selected = (font, lines, spacing, line_height)
                    break
            if selected is None:
                raise ValueError("Arabic text does not fit; manual typesetting is required.")

            font, lines, spacing, line_height = selected
            sample = image.crop((left, top, right, bottom)).convert("L")
            mean_luma = sample.resize((1, 1)).getpixel((0, 0))
            fill = (20, 20, 20) if mean_luma >= 128 else (250, 250, 250)
            stroke = (250, 250, 250) if mean_luma >= 128 else (20, 20, 20)
            center_x, center_y = (left + right) // 2, (top + bottom) // 2
            total_height = len(lines) * line_height + (len(lines) - 1) * spacing
            y = center_y - total_height // 2 + line_height // 2
            for line in lines:
                draw.text(
                    (center_x, y), line, font=font, fill=fill,
                    anchor="mm", direction="rtl", align="center",
                    stroke_width=max(0, size // 24), stroke_fill=stroke,
                )
                y += line_height + spacing

        output_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(output_path, format="WEBP", quality=95, method=4)
