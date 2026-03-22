import base64
import io
import json
import re
from typing import Any, Dict, List, Optional

import chess

try:
    import numpy as np
except Exception:
    np = None

try:
    from PIL import Image
except Exception:
    Image = None

try:
    from groq import Groq
except Exception:
    Groq = None


class VisionModule:
    """Extract chess position (FEN) from a board image using a vision-capable model."""

    FEN_REGEX = re.compile(
        r"\b(?:[prnbqkPRNBQK1-8]+/){7}[prnbqkPRNBQK1-8]+(?:\s[wb]\s(?:K?Q?k?q?|-)"
        r"\s(?:[a-h][36]|-)\s\d+\s\d+)?\b"
    )

    STATUS_MESSAGES = {
        chess.STATUS_NO_WHITE_KING: "missing white king",
        chess.STATUS_NO_BLACK_KING: "missing black king",
        chess.STATUS_TOO_MANY_KINGS: "too many kings",
        chess.STATUS_TOO_MANY_WHITE_PAWNS: "too many white pawns",
        chess.STATUS_TOO_MANY_BLACK_PAWNS: "too many black pawns",
        chess.STATUS_TOO_MANY_WHITE_PIECES: "too many white pieces",
        chess.STATUS_TOO_MANY_BLACK_PIECES: "too many black pieces",
        chess.STATUS_PAWNS_ON_BACKRANK: "pawns on back rank",
        chess.STATUS_BAD_CASTLING_RIGHTS: "invalid castling rights",
        chess.STATUS_INVALID_EP_SQUARE: "invalid en-passant square",
        chess.STATUS_OPPOSITE_CHECK: "both kings in check",
        chess.STATUS_EMPTY: "empty board",
        chess.STATUS_RACE_CHECK: "invalid race/check status",
        chess.STATUS_RACE_OVER: "race already over",
        chess.STATUS_RACE_MATERIAL: "invalid race material",
        chess.STATUS_TOO_MANY_CHECKERS: "too many checkers",
        chess.STATUS_IMPOSSIBLE_CHECK: "impossible check",
    }

    def __init__(
        self,
        provider: str = "groq",
        model: str = "meta-llama/llama-4-scout-17b-16e-instruct",
    ):
        self.provider = str(provider or "").strip().lower()
        self.model = model
        self.client = None

        if self.provider == "groq" and Groq:
            self.client = Groq()

    def _complete_fen(self, fen_candidate: str) -> str:
        """Fill missing FEN fields with safe defaults."""
        parts = fen_candidate.strip().split()
        if parts:
            parts[0] = self._normalize_piece_placement(parts[0])
        if len(parts) == 1:
            return f"{parts[0]} w - - 0 1"
        while len(parts) < 6:
            defaults = ["w", "-", "-", "0", "1"]
            parts.append(defaults[len(parts) - 1])
        return " ".join(parts[:6])

    def _normalize_piece_placement(self, placement: str) -> str:
        """
        Normalize common malformed placement strings by padding short ranks.

        Example recovered:
        - 'ppppppp' -> 'ppppppp1'
        """
        ranks = str(placement or "").strip().split("/")
        if len(ranks) != 8:
            return placement

        normalized_ranks: List[str] = []
        for rank in ranks:
            cells: List[str] = []
            try:
                for token in rank:
                    if token in "PNBRQKpnbrqk":
                        cells.append(token)
                    elif token.isdigit():
                        count = int(token)
                        if count < 1 or count > 8:
                            return placement
                        cells.extend([""] * count)
                    else:
                        return placement
            except Exception:
                return placement

            # If a rank is short (common OCR omission), pad empties on the right.
            if len(cells) < 8:
                cells.extend([""] * (8 - len(cells)))
            # If a rank is overfull, don't guess; keep original for later repair prompt.
            if len(cells) > 8:
                return placement
            normalized_ranks.append(self._compress_rank(cells))

        return "/".join(normalized_ranks)

    def _extract_json(self, text: str) -> Optional[Dict[str, Any]]:
        cleaned = str(text or "").strip()
        if not cleaned:
            return None

        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`").replace("json", "", 1).strip()

        try:
            data = json.loads(cleaned)
            return data if isinstance(data, dict) else None
        except Exception:
            pass

        first = cleaned.find("{")
        last = cleaned.rfind("}")
        if first >= 0 and last > first:
            try:
                data = json.loads(cleaned[first : last + 1])
                return data if isinstance(data, dict) else None
            except Exception:
                return None

        return None

    def _status_reasons(self, status: int) -> str:
        if status == chess.STATUS_VALID:
            return "valid"
        reasons = []
        for flag, message in self.STATUS_MESSAGES.items():
            if status & flag:
                reasons.append(message)
        return ", ".join(reasons) if reasons else f"unknown status ({status})"

    def _validate_fen(self, fen: str) -> Dict[str, Any]:
        board = chess.Board(fen)
        status = board.status()
        return {
            "board": board,
            "status": status,
            "is_valid": status == chess.STATUS_VALID and board.is_valid(),
            "reasons": self._status_reasons(status),
        }

    def _call_vision_model(self, image_data: str, prompt: str) -> str:
        response = self.client.chat.completions.create(
            model=self.model,
            temperature=0,
            max_tokens=320,
            messages=[
                {"role": "system", "content": "Return strict JSON only."},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": image_data, "detail": "high"}},
                    ],
                },
            ],
        )
        return (response.choices[0].message.content or "").strip()

    def _extract_candidate_and_confidence(self, text: str) -> Dict[str, Any]:
        parsed = self._extract_json(text)

        fen_candidate = None
        confidence = None
        if parsed:
            fen_candidate = str(parsed.get("fen", "")).strip()
            try:
                confidence = (
                    float(parsed.get("confidence"))
                    if parsed.get("confidence") is not None
                    else None
                )
            except Exception:
                confidence = None

        if not fen_candidate:
            match = self.FEN_REGEX.search(text)
            fen_candidate = match.group(0).strip() if match else ""

        return {"fen_candidate": fen_candidate, "confidence": confidence}

    def _normalize_confidence(self, value: Optional[float], default: float = 0.5) -> float:
        if value is None:
            return default
        try:
            return max(0.0, min(1.0, float(value)))
        except Exception:
            return default

    def _extract_candidate(self, image_data: str, prompt: str, label: str) -> Dict[str, Any]:
        raw_text = self._call_vision_model(image_data, prompt)
        extracted = self._extract_candidate_and_confidence(raw_text)
        fen_candidate = extracted["fen_candidate"]
        confidence = extracted["confidence"]

        if not fen_candidate:
            return {
                "label": label,
                "raw_response": raw_text,
                "fen_candidate": "",
                "completed_fen": "",
                "confidence": confidence,
                "is_valid": False,
                "reasons": "missing FEN",
                "board": None,
            }

        completed_fen = self._complete_fen(fen_candidate)
        try:
            validation = self._validate_fen(completed_fen)
            return {
                "label": label,
                "raw_response": raw_text,
                "fen_candidate": fen_candidate,
                "completed_fen": completed_fen,
                "confidence": confidence,
                "is_valid": bool(validation["is_valid"]),
                "reasons": validation["reasons"],
                "board": validation["board"],
            }
        except Exception as exc:
            return {
                "label": label,
                "raw_response": raw_text,
                "fen_candidate": fen_candidate,
                "completed_fen": completed_fen,
                "confidence": confidence,
                "is_valid": False,
                "reasons": f"invalid fen: {exc}",
                "board": None,
            }

    def _decode_image_array(self, image_data: str) -> Optional["np.ndarray"]:
        if np is None or Image is None:
            return None
        if not image_data or not isinstance(image_data, str):
            return None
        if not image_data.startswith("data:image"):
            return None

        try:
            encoded = image_data.split(",", 1)[1]
            raw = base64.b64decode(encoded, validate=False)
            img = Image.open(io.BytesIO(raw)).convert("RGB")
            arr = np.array(img)
            if arr.ndim != 3 or arr.shape[2] < 3:
                return None
            return arr[:, :, :3]
        except Exception:
            return None

    def _largest_component_bbox(self, mask: "np.ndarray") -> Optional[Dict[str, int]]:
        h, w = mask.shape
        visited = np.zeros((h, w), dtype=np.uint8)
        best = None
        best_area = 0

        for y in range(h):
            for x in range(w):
                if not mask[y, x] or visited[y, x]:
                    continue
                stack = [(y, x)]
                visited[y, x] = 1
                area = 0
                min_x = max_x = x
                min_y = max_y = y

                while stack:
                    cy, cx = stack.pop()
                    area += 1
                    if cx < min_x:
                        min_x = cx
                    if cx > max_x:
                        max_x = cx
                    if cy < min_y:
                        min_y = cy
                    if cy > max_y:
                        max_y = cy

                    if cy > 0 and mask[cy - 1, cx] and not visited[cy - 1, cx]:
                        visited[cy - 1, cx] = 1
                        stack.append((cy - 1, cx))
                    if cy + 1 < h and mask[cy + 1, cx] and not visited[cy + 1, cx]:
                        visited[cy + 1, cx] = 1
                        stack.append((cy + 1, cx))
                    if cx > 0 and mask[cy, cx - 1] and not visited[cy, cx - 1]:
                        visited[cy, cx - 1] = 1
                        stack.append((cy, cx - 1))
                    if cx + 1 < w and mask[cy, cx + 1] and not visited[cy, cx + 1]:
                        visited[cy, cx + 1] = 1
                        stack.append((cy, cx + 1))

                if area > best_area:
                    best_area = area
                    best = {
                        "x0": min_x,
                        "y0": min_y,
                        "x1": max_x,
                        "y1": max_y,
                        "area": area,
                    }
        return best

    def _extract_board_bbox_from_colors(self, rgb: "np.ndarray") -> Optional[Dict[str, Any]]:
        if np is None or Image is None:
            return None

        h, w, _ = rgb.shape
        max_side = max(h, w)
        scale = max_side / 320.0 if max_side > 320 else 1.0
        sw = max(1, int(round(w / scale)))
        sh = max(1, int(round(h / scale)))

        if scale > 1.0:
            small = np.array(Image.fromarray(rgb).resize((sw, sh), Image.BILINEAR), dtype=np.uint8)
        else:
            small = rgb
            sw = w
            sh = h

        small_f = small.astype(np.float32)
        light = np.array([240.0, 217.0, 181.0], dtype=np.float32)
        dark = np.array([186.0, 202.0, 68.0], dtype=np.float32)
        dist_light = np.linalg.norm(small_f - light, axis=2)
        dist_dark = np.linalg.norm(small_f - dark, axis=2)
        mask = (dist_light < 40.0) | (dist_dark < 46.0)

        if int(mask.sum()) < 400:
            return None

        comp = self._largest_component_bbox(mask)
        if not comp:
            return None

        bw = comp["x1"] - comp["x0"] + 1
        bh = comp["y1"] - comp["y0"] + 1
        if bw < 90 or bh < 90:
            return None
        ratio = bw / float(bh)
        if ratio < 0.72 or ratio > 1.38:
            return None

        crop_mask = mask[comp["y0"] : comp["y1"] + 1, comp["x0"] : comp["x1"] + 1]
        coverage = float(crop_mask.mean())
        if coverage < 0.35:
            return None

        sx = w / float(sw)
        sy = h / float(sh)
        x0 = int(round(comp["x0"] * sx))
        y0 = int(round(comp["y0"] * sy))
        x1 = int(round((comp["x1"] + 1) * sx)) - 1
        y1 = int(round((comp["y1"] + 1) * sy)) - 1

        x0 = max(0, min(w - 1, x0))
        y0 = max(0, min(h - 1, y0))
        x1 = max(0, min(w - 1, x1))
        y1 = max(0, min(h - 1, y1))
        if x1 <= x0 or y1 <= y0:
            return None

        # Normalize to a square region (board shape).
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        side = int(round(min(x1 - x0 + 1, y1 - y0 + 1)))
        half = side / 2.0
        sq_x0 = int(round(cx - half))
        sq_y0 = int(round(cy - half))
        sq_x1 = sq_x0 + side - 1
        sq_y1 = sq_y0 + side - 1

        if sq_x0 < 0:
            sq_x1 -= sq_x0
            sq_x0 = 0
        if sq_y0 < 0:
            sq_y1 -= sq_y0
            sq_y0 = 0
        if sq_x1 >= w:
            shift = sq_x1 - (w - 1)
            sq_x0 -= shift
            sq_x1 = w - 1
        if sq_y1 >= h:
            shift = sq_y1 - (h - 1)
            sq_y0 -= shift
            sq_y1 = h - 1

        if sq_x0 < 0 or sq_y0 < 0 or sq_x1 <= sq_x0 or sq_y1 <= sq_y0:
            return None

        return {
            "bbox": (sq_x0, sq_y0, sq_x1, sq_y1),
            "coverage": coverage,
            "scale": scale,
        }

    def _compute_square_scores(self, rgb: "np.ndarray", bbox: tuple[int, int, int, int]) -> "np.ndarray":
        x0, y0, x1, y1 = bbox
        board = rgb[y0 : y1 + 1, x0 : x1 + 1]
        h, w, _ = board.shape
        cell_h = h / 8.0
        cell_w = w / 8.0
        scores = np.zeros((8, 8), dtype=np.float32)

        light = np.array([240.0, 217.0, 181.0], dtype=np.float32)
        dark = np.array([186.0, 202.0, 68.0], dtype=np.float32)

        for r in range(8):
            for c in range(8):
                yy0 = int(round(r * cell_h))
                yy1 = int(round((r + 1) * cell_h))
                xx0 = int(round(c * cell_w))
                xx1 = int(round((c + 1) * cell_w))
                patch = board[yy0:yy1, xx0:xx1]
                if patch.size == 0:
                    continue

                ph, pw, _ = patch.shape
                pad_y = max(1, int(ph * 0.20))
                pad_x = max(1, int(pw * 0.20))
                center = patch[pad_y : ph - pad_y, pad_x : pw - pad_x]
                if center.size == 0:
                    center = patch

                center_f = center.astype(np.float32)
                gray = 0.299 * center_f[:, :, 0] + 0.587 * center_f[:, :, 1] + 0.114 * center_f[:, :, 2]

                std = float(gray.std())
                gx = float(np.abs(np.diff(gray, axis=1)).mean()) if gray.shape[1] > 1 else 0.0
                gy = float(np.abs(np.diff(gray, axis=0)).mean()) if gray.shape[0] > 1 else 0.0

                dist_light = np.linalg.norm(center_f - light, axis=2)
                dist_dark = np.linalg.norm(center_f - dark, axis=2)
                non_board_ratio = float((np.minimum(dist_light, dist_dark) > 22.0).mean())

                scores[r, c] = std + 0.65 * (gx + gy) + 70.0 * non_board_ratio
        return scores

    def _scores_to_occupancy(self, scores: "np.ndarray") -> tuple["np.ndarray", float]:
        vals = scores.reshape(-1)
        sorted_vals = np.sort(vals)
        best_thresh = float(np.median(vals))
        best_loss = float("inf")

        for k in range(8, 56):
            t = float((sorted_vals[k - 1] + sorted_vals[k]) / 2.0)
            low = vals[vals <= t]
            high = vals[vals > t]
            if len(low) < 8 or len(high) < 8:
                continue
            loss = float(low.var() * len(low) + high.var() * len(high))
            if loss < best_loss:
                best_loss = loss
                best_thresh = t

        occupancy = (scores > best_thresh).astype(np.uint8)
        return occupancy, best_thresh

    def _transform_grid(self, grid: "np.ndarray", mode: str) -> "np.ndarray":
        if mode == "identity":
            return grid.copy()
        if mode == "rot180":
            return np.flip(np.flip(grid, axis=0), axis=1)
        if mode == "flip_h":
            return np.flip(grid, axis=1)
        if mode == "flip_v":
            return np.flip(grid, axis=0)
        return grid.copy()

    def _fen_occupancy_grid(self, fen: str) -> "np.ndarray":
        board = chess.Board(fen)
        grid = np.zeros((8, 8), dtype=np.uint8)
        for r in range(8):
            for c in range(8):
                sq = chess.square(c, 7 - r)  # top-left is a8
                grid[r, c] = 1 if board.piece_at(sq) else 0
        return grid

    def _try_local_sync_with_current_board(self, image_data: str, current_fen: str) -> Optional[Dict[str, Any]]:
        if np is None or Image is None:
            return None
        if not current_fen:
            return None

        rgb = self._decode_image_array(image_data)
        if rgb is None:
            return None

        board_box = self._extract_board_bbox_from_colors(rgb)
        if not board_box:
            return {"matched": False, "reason": "board_not_detected"}

        occ_scores = self._compute_square_scores(rgb, board_box["bbox"])
        occ_grid, _ = self._scores_to_occupancy(occ_scores)
        current_grid = self._fen_occupancy_grid(current_fen)

        best_sim = -1.0
        best_mode = "identity"
        best_piece_count_diff = 64
        best_square_mismatches = 64
        for mode in ("identity", "rot180", "flip_h", "flip_v"):
            transformed = self._transform_grid(occ_grid, mode)
            matches = int((transformed == current_grid).sum())
            sim = matches / 64.0
            count_diff = abs(int(transformed.sum()) - int(current_grid.sum()))
            sq_mismatch = 64 - matches
            if (sim > best_sim) or (sim == best_sim and count_diff < best_piece_count_diff):
                best_sim = sim
                best_mode = mode
                best_piece_count_diff = count_diff
                best_square_mismatches = sq_mismatch

        matched = (best_sim >= 0.92) and (best_piece_count_diff <= 2) and (best_square_mismatches <= 6)
        return {
            "matched": matched,
            "similarity": round(best_sim, 3),
            "orientation": best_mode,
            "piece_count_diff": best_piece_count_diff,
            "square_mismatches": best_square_mismatches,
            "coverage": round(float(board_box.get("coverage", 0.0)), 3),
            "reason": "matched_current_board" if matched else "insufficient_similarity",
        }

    def _verify_fen_match(self, image_data: str, fen: str) -> Dict[str, Any]:
        prompt = (
            "You are verifying whether a candidate chess FEN matches the board image.\n"
            "Compare piece locations and piece colors carefully.\n"
            "Return ONLY JSON with keys:\n"
            "{\"match_score\": 0..1, \"mismatch_count\": int, \"ok\": true|false, \"notes\": \"short\"}\n"
            f"Candidate FEN: {fen}"
        )
        text = self._call_vision_model(image_data, prompt)
        parsed = self._extract_json(text) or {}

        match_score = None
        mismatch_count = None
        ok = None
        try:
            if parsed.get("match_score") is not None:
                match_score = float(parsed.get("match_score"))
                # Accept percent-style outputs from verifier models (e.g. 73 => 0.73).
                if match_score > 1.0 and match_score <= 100.0:
                    match_score = match_score / 100.0
        except Exception:
            match_score = None
        try:
            if parsed.get("mismatch_count") is not None:
                mismatch_count = int(parsed.get("mismatch_count"))
        except Exception:
            mismatch_count = None
        if isinstance(parsed.get("ok"), bool):
            ok = parsed.get("ok")

        if mismatch_count is not None and mismatch_count < 0:
            mismatch_count = None

        if match_score is not None:
            match_score = self._normalize_confidence(match_score, default=0.5)

        reliable = (
            match_score is not None
            or mismatch_count is not None
            or ok is not None
        )

        # Mark self-contradictory verifier output as unreliable.
        if match_score is not None and mismatch_count is not None:
            if (match_score <= 0.15 and mismatch_count <= 2) or (
                match_score >= 0.85 and mismatch_count >= 10
            ):
                reliable = False
        if ok is False and match_score is not None and mismatch_count is not None:
            if match_score >= 0.85 and mismatch_count <= 1:
                reliable = False
        if ok is True and match_score is not None and mismatch_count is not None:
            if match_score <= 0.15 and mismatch_count >= 10:
                reliable = False

        return {
            "match_score": match_score,
            "mismatch_count": mismatch_count,
            "ok": ok,
            "reliable": reliable,
            "raw_response": text,
            "notes": str(parsed.get("notes", "")).strip(),
        }

    def _piece_placement(self, fen: str) -> str:
        return fen.split(" ")[0].strip()

    def _board_square_diff(self, board_a: chess.Board, board_b: chess.Board) -> int:
        diff = 0
        for sq in chess.SQUARES:
            pa = board_a.piece_at(sq)
            pb = board_b.piece_at(sq)
            sa = pa.symbol() if pa else None
            sb = pb.symbol() if pb else None
            if sa != sb:
                diff += 1
        return diff

    def _expand_rank(self, rank: str) -> List[str]:
        cells: List[str] = []
        for token in rank:
            if token.isdigit():
                cells.extend([""] * int(token))
            else:
                cells.append(token)
        if len(cells) != 8:
            raise ValueError(f"bad rank width: {rank}")
        return cells

    def _compress_rank(self, cells: List[str]) -> str:
        out: List[str] = []
        empty = 0
        for cell in cells:
            if not cell:
                empty += 1
                continue
            if empty:
                out.append(str(empty))
                empty = 0
            out.append(cell)
        if empty:
            out.append(str(empty))
        return "".join(out)

    def _placement_to_grid(self, placement: str) -> List[List[str]]:
        ranks = placement.split("/")
        if len(ranks) != 8:
            raise ValueError("piece placement must have 8 ranks")
        return [self._expand_rank(rank) for rank in ranks]

    def _grid_to_placement(self, grid: List[List[str]]) -> str:
        if len(grid) != 8 or any(len(row) != 8 for row in grid):
            raise ValueError("grid must be 8x8")
        return "/".join(self._compress_rank(row) for row in grid)

    def _apply_transform(self, placement: str, transform: str) -> str:
        grid = self._placement_to_grid(placement)

        if transform == "identity":
            new_grid = [row[:] for row in grid]
        elif transform == "rot180":
            new_grid = [list(reversed(row)) for row in reversed(grid)]
        elif transform == "flip_h":
            new_grid = [list(reversed(row)) for row in grid]
        elif transform == "flip_v":
            new_grid = [row[:] for row in reversed(grid)]
        else:
            raise ValueError(f"unknown transform: {transform}")

        return self._grid_to_placement(new_grid)

    def _fen_with_new_placement(self, fen: str, placement: str) -> str:
        parts = self._complete_fen(fen).split(" ")
        parts[0] = placement
        return " ".join(parts[:6])

    def _choose_between(self, image_data: str, candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
        if len(candidates) < 2:
            return {"choice": candidates[0]["label"] if candidates else None, "confidence": None}

        labels = [c["label"] for c in candidates]
        prompt = (
            "You are verifying which extracted chessboard FEN best matches the image.\n"
            "Return ONLY JSON: {\"choice\": \"A|B|NEITHER\", \"confidence\": 0..1, \"reason\": \"short\"}\n\n"
            f"A: {candidates[0]['completed_fen']}\n"
            f"B: {candidates[1]['completed_fen']}\n"
            "Pick the board that best matches the piece placement in the image."
        )

        text = self._call_vision_model(image_data, prompt)
        parsed = self._extract_json(text) or {}
        raw_choice = str(parsed.get("choice", "")).strip().upper()
        choice = raw_choice if raw_choice in labels or raw_choice == "NEITHER" else None
        conf = None
        try:
            if parsed.get("confidence") is not None:
                conf = float(parsed.get("confidence"))
        except Exception:
            conf = None
        return {"choice": choice, "confidence": conf, "raw_response": text}

    def _choose_orientation(self, image_data: str, fen: str) -> Dict[str, Any]:
        placement = self._piece_placement(fen)
        variants = {
            "ORIGINAL": fen,
            "ROT180": self._fen_with_new_placement(fen, self._apply_transform(placement, "rot180")),
            "FLIP_H": self._fen_with_new_placement(fen, self._apply_transform(placement, "flip_h")),
            "FLIP_V": self._fen_with_new_placement(fen, self._apply_transform(placement, "flip_v")),
        }

        valid_variants: Dict[str, str] = {}
        for name, candidate_fen in variants.items():
            try:
                if self._validate_fen(candidate_fen)["is_valid"]:
                    valid_variants[name] = candidate_fen
            except Exception:
                continue

        if len(valid_variants) <= 1:
            return {"orientation": "ORIGINAL", "fen": fen, "confidence": None}

        prompt_lines = [
            "You are verifying board orientation for extracted chessboard position.",
            "Return ONLY JSON: {\"choice\": \"ORIGINAL|ROT180|FLIP_H|FLIP_V\", \"confidence\": 0..1}.",
            "Choose the candidate that best matches piece coordinates in the image.",
            "",
        ]
        for name in ("ORIGINAL", "ROT180", "FLIP_H", "FLIP_V"):
            if name in valid_variants:
                prompt_lines.append(f"{name}: {valid_variants[name]}")
        prompt = "\n".join(prompt_lines)

        text = self._call_vision_model(image_data, prompt)
        parsed = self._extract_json(text) or {}
        choice = str(parsed.get("choice", "ORIGINAL")).strip().upper()
        if choice not in valid_variants:
            choice = "ORIGINAL"

        conf = None
        try:
            if parsed.get("confidence") is not None:
                conf = float(parsed.get("confidence"))
        except Exception:
            conf = None

        # Be conservative: only apply non-original orientation when the verifier is strong.
        if choice != "ORIGINAL" and self._normalize_confidence(conf, default=0.0) < 0.75:
            choice = "ORIGINAL"

        return {
            "orientation": choice,
            "fen": valid_variants[choice],
            "confidence": conf,
            "raw_response": text,
        }

    def extract_fen(self, image_data: str, current_fen: Optional[str] = None) -> Dict[str, Any]:
        if self.provider != "groq":
            raise RuntimeError(
                f"Vision provider '{self.provider}' is not supported in this build."
            )
        if not self.client:
            raise RuntimeError(
                "Vision client not initialized. Check GROQ_API_KEY and groq package install."
            )
        if not image_data or not isinstance(image_data, str):
            raise ValueError("image_data is required")

        local_sync = self._try_local_sync_with_current_board(image_data, current_fen or "")
        if local_sync and local_sync.get("matched"):
            # Deterministic local sync: uploaded screenshot matches current app board occupancy.
            board = chess.Board(current_fen)
            return {
                "fen": board.fen(),
                "confidence": round(max(0.92, float(local_sync.get("similarity", 0.92))), 3),
                "raw_response": "",
                "validation_reasons": "valid",
                "consensus": 1.0,
                "orientation": local_sync.get("orientation", "identity"),
                "match_score": float(local_sync.get("similarity", 0.92)),
                "mismatch_count": int(local_sync.get("square_mismatches", 0)),
                "verifier_ok": True,
                "verifier_reliable": True,
                "verifier_notes": "Local screenshot sync matched current board.",
                "vision_method": "local_sync_current_board",
                "local_sync_similarity": local_sync.get("similarity"),
                "local_sync_piece_count_diff": local_sync.get("piece_count_diff"),
                "local_sync_square_mismatches": local_sync.get("square_mismatches"),
                "local_sync_coverage": local_sync.get("coverage"),
                "debug_candidates": [],
                "chooser_confidence": None,
            }

        primary_prompt = (
            "You are a chessboard vision assistant.\n"
            "Task: read the board position exactly from the image and return ONLY JSON:\n"
            "{\"fen\":\"full FEN if possible\",\"confidence\":0..1}\n"
            "Rules:\n"
            "- Do not add pieces that are not visible.\n"
            "- Preserve piece colors and exact squares.\n"
            "- If uncertain, lower confidence."
        )

        first = self._extract_candidate(image_data, primary_prompt, label="A")

        verify_prompt = (
            "Verify and correct this extracted FEN against the same image.\n"
            "Candidate FEN:\n"
            f"{first.get('completed_fen') or first.get('fen_candidate')}\n\n"
            "Re-check all 64 squares and return ONLY JSON:\n"
            "{\"fen\":\"corrected full FEN\",\"confidence\":0..1}\n"
            "If the candidate is already correct, return it unchanged.\n"
            "Each of the 8 FEN ranks must sum to exactly 8 squares."
        )
        second = self._extract_candidate(image_data, verify_prompt, label="B")

        valid_candidates = [c for c in (first, second) if c.get("is_valid")]
        chosen: Optional[Dict[str, Any]] = None
        consensus = 0.0
        chooser_conf = None

        if len(valid_candidates) == 2:
            same_placement = (
                self._piece_placement(valid_candidates[0]["completed_fen"])
                == self._piece_placement(valid_candidates[1]["completed_fen"])
            )
            if same_placement:
                consensus = 1.0
                chosen = max(
                    valid_candidates,
                    key=lambda c: self._normalize_confidence(c.get("confidence"), default=0.5),
                )
            else:
                chooser = self._choose_between(image_data, valid_candidates)
                chooser_conf = self._normalize_confidence(chooser.get("confidence"), default=0.5)
                consensus = chooser_conf
                if chooser.get("choice") in {"A", "B"}:
                    chosen = next(
                        (c for c in valid_candidates if c["label"] == chooser["choice"]),
                        None,
                    )
                if chosen is None:
                    chosen = max(
                        valid_candidates,
                        key=lambda c: self._normalize_confidence(
                            c.get("confidence"), default=0.5
                        ),
                    )
        elif len(valid_candidates) == 1:
            chosen = valid_candidates[0]
            consensus = 0.6
        else:
            repair_prompt = (
                "The previous extraction failed legality checks.\n"
                f"A reasons: {first.get('reasons')}\n"
                f"B reasons: {second.get('reasons')}\n\n"
                "Re-read the board carefully and return ONLY JSON:\n"
                "{\"fen\":\"corrected full FEN\",\"confidence\":0..1}\n"
                "Constraints:\n"
                "1) Exactly one white king and one black king.\n"
                "2) At most 8 pawns per side.\n"
                "3) No pawns on rank 1 or rank 8.\n"
                "4) Standard chess legality.\n"
                "5) Each of the 8 FEN ranks must sum to exactly 8 squares."
            )
            repaired = self._extract_candidate(image_data, repair_prompt, label="R")
            if repaired.get("is_valid"):
                chosen = repaired
                consensus = 0.5

        if not chosen:
            detail = (
                f"A: {first.get('reasons', 'invalid')}; "
                f"B: {second.get('reasons', 'invalid')}"
            )
            if 'repaired' in locals():
                detail += f"; R: {repaired.get('reasons', 'invalid')}"
            raise ValueError(f"Could not extract a legal board from image. {detail}")

        orientation_data = self._choose_orientation(image_data, chosen["completed_fen"])
        oriented_fen = orientation_data["fen"]
        orientation_name = orientation_data.get("orientation", "ORIGINAL")
        orientation_conf = self._normalize_confidence(
            orientation_data.get("confidence"),
            default=0.5,
        )

        validation = self._validate_fen(oriented_fen)
        if not validation["is_valid"]:
            raise ValueError(
                f"Extracted FEN failed legality checks: {validation['reasons']}. "
                "Try a clearer top-down board photo."
            )

        # If the model hallucinated a near-start board while local sync says image likely
        # matches current app board, trust local deterministic signal.
        local_sync_similarity = local_sync.get("similarity") if local_sync else None
        local_sync_piece_count_diff = local_sync.get("piece_count_diff") if local_sync else None
        local_sync_square_mismatches = local_sync.get("square_mismatches") if local_sync else None
        local_sync_coverage = local_sync.get("coverage") if local_sync else None

        if current_fen and local_sync and local_sync_similarity is not None:
            try:
                start_board = chess.Board()
                current_board = chess.Board(current_fen)
                extracted_board = validation["board"]
                current_vs_start = self._board_square_diff(current_board, start_board)
                extracted_vs_start = self._board_square_diff(extracted_board, start_board)
                current_vs_extracted = self._board_square_diff(current_board, extracted_board)

                if (
                    float(local_sync_similarity) >= 0.68
                    and current_vs_extracted >= 8
                    and (local_sync_piece_count_diff is None or int(local_sync_piece_count_diff) <= 10)
                    and (local_sync_square_mismatches is None or int(local_sync_square_mismatches) <= 22)
                ):
                    return {
                        "fen": current_board.fen(),
                        "confidence": round(max(0.78, float(local_sync_similarity)), 3),
                        "raw_response": chosen.get("raw_response", ""),
                        "validation_reasons": "valid",
                        "consensus": round(consensus, 3),
                        "orientation": local_sync.get("orientation", "identity"),
                        "match_score": round(float(local_sync_similarity), 3),
                        "mismatch_count": int(local_sync_square_mismatches or 0),
                        "verifier_ok": True,
                        "verifier_reliable": True,
                        "verifier_notes": (
                            "LLM extraction override: local screenshot sync favored current board."
                        ),
                        "vision_method": "local_sync_override_current_board",
                        "local_sync_similarity": local_sync_similarity,
                        "local_sync_piece_count_diff": local_sync_piece_count_diff,
                        "local_sync_square_mismatches": local_sync_square_mismatches,
                        "local_sync_coverage": local_sync_coverage,
                        "debug_candidates": [
                            {
                                "label": first.get("label"),
                                "fen": first.get("completed_fen"),
                                "is_valid": first.get("is_valid"),
                                "reasons": first.get("reasons"),
                            },
                            {
                                "label": second.get("label"),
                                "fen": second.get("completed_fen"),
                                "is_valid": second.get("is_valid"),
                                "reasons": second.get("reasons"),
                            },
                        ],
                        "chooser_confidence": chooser_conf,
                        "current_vs_start_squares": current_vs_start,
                        "extracted_vs_start_squares": extracted_vs_start,
                        "current_vs_extracted_squares": current_vs_extracted,
                    }
            except Exception:
                pass

        verification = self._verify_fen_match(image_data, oriented_fen)
        verify_score = verification.get("match_score")
        mismatch_count = verification.get("mismatch_count")
        verifier_ok = verification.get("ok")
        verifier_reliable = bool(verification.get("reliable"))

        model_conf = self._normalize_confidence(chosen.get("confidence"), default=0.5)
        verify_component = verify_score if verify_score is not None else 0.5
        confidence = (
            (model_conf * 0.45)
            + (consensus * 0.25)
            + (orientation_conf * 0.10)
            + (verify_component * 0.20)
        )
        if orientation_name != "ORIGINAL":
            confidence = max(0.0, confidence - 0.08)
        if verifier_ok is False:
            confidence = max(0.0, confidence - 0.15)
        if mismatch_count is not None and mismatch_count >= 8:
            confidence = max(0.0, confidence - 0.10)
        confidence = max(0.0, min(1.0, confidence))

        board = validation["board"]
        return {
            "fen": board.fen(),
            "confidence": round(confidence, 3),
            "raw_response": chosen.get("raw_response", ""),
            "validation_reasons": validation["reasons"],
            "consensus": round(consensus, 3),
            "orientation": orientation_name,
            "match_score": round(verify_score, 3) if verify_score is not None else None,
            "mismatch_count": mismatch_count,
            "verifier_ok": verifier_ok,
            "verifier_reliable": verifier_reliable,
            "verifier_notes": verification.get("notes"),
            "vision_method": "groq_llm_vision",
            "local_sync_similarity": local_sync_similarity,
            "local_sync_piece_count_diff": local_sync_piece_count_diff,
            "local_sync_square_mismatches": local_sync_square_mismatches,
            "local_sync_coverage": local_sync_coverage,
            "debug_candidates": [
                {
                    "label": first.get("label"),
                    "fen": first.get("completed_fen"),
                    "is_valid": first.get("is_valid"),
                    "reasons": first.get("reasons"),
                },
                {
                    "label": second.get("label"),
                    "fen": second.get("completed_fen"),
                    "is_valid": second.get("is_valid"),
                    "reasons": second.get("reasons"),
                },
            ],
            "chooser_confidence": chooser_conf,
        }
