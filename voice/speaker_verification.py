from __future__ import annotations

import json
import math
from array import array
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SpeakerVerificationResult:
    ok: bool
    score: float
    threshold: float
    message: str


class SpeakerVerificationService:
    PROFILE_VERSION = 1
    SAMPLE_RATE = 16000
    SAMPLE_WIDTH_BYTES = 2
    MIN_SEGMENT_COUNT = 4
    MIN_SEGMENT_SECONDS = 3
    DEFAULT_THRESHOLD = 0.80
    ENGINE = "resemblyzer"

    def __init__(self, profile_path: Path) -> None:
        self.profile_path = profile_path
        self.profile_path.parent.mkdir(parents=True, exist_ok=True)

    def has_profile(self) -> bool:
        return self.is_enabled()

    def has_enrolled_profile(self) -> bool:
        profile = self._load_profile()
        return bool(
            profile
            and profile.get("engine") == self.ENGINE
            and profile.get("embedding")
        )

    def is_enabled(self) -> bool:
        profile = self._load_profile()
        return bool(
            profile
            and profile.get("enabled")
            and profile.get("engine") == self.ENGINE
            and profile.get("embedding")
        )

    def set_enabled(self, enabled: bool) -> None:
        profile = self._load_profile()
        if not profile or not profile.get("embedding"):
            if enabled:
                raise ValueError("请先录入声纹，再启用声纹模式。")
            return
        if profile.get("engine") != self.ENGINE:
            if enabled:
                raise ValueError("当前声纹档案来自旧算法，请重新录入声纹。")
            return

        profile["enabled"] = enabled
        self._write_profile(profile)

    def enroll_from_pcm_segments(self, segments: list[bytes]) -> SpeakerVerificationResult:
        min_segment_bytes = self.SAMPLE_RATE * self.SAMPLE_WIDTH_BYTES * self.MIN_SEGMENT_SECONDS
        clean_segments = [segment for segment in segments if len(segment) >= min_segment_bytes]
        if len(clean_segments) < self.MIN_SEGMENT_COUNT:
            return SpeakerVerificationResult(
                False,
                0.0,
                self.DEFAULT_THRESHOLD,
                f"有效录音不足，请按提示录满 {self.MIN_SEGMENT_COUNT} 段。",
            )

        try:
            embeddings = [self._extract_embedding(segment) for segment in clean_segments]
        except RuntimeError as exc:
            return SpeakerVerificationResult(False, 0.0, self.DEFAULT_THRESHOLD, str(exc))

        embedding = self._average_embeddings(embeddings)
        profile = {
            "version": self.PROFILE_VERSION,
            "enabled": True,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "sample_rate": self.SAMPLE_RATE,
            "segment_count": len(clean_segments),
            "min_segment_seconds": self.MIN_SEGMENT_SECONDS,
            "threshold": self.DEFAULT_THRESHOLD,
            "embedding": embedding,
            "engine": self.ENGINE,
        }
        self._write_profile(profile)
        return SpeakerVerificationResult(True, 1.0, self.DEFAULT_THRESHOLD, "声纹录入完成。")

    def verify_wake_audio(
        self,
        pcm: bytes,
        threshold: float | None = None,
    ) -> SpeakerVerificationResult:
        return self._verify_audio(
            pcm,
            threshold=threshold,
            accepted_message="声纹验证通过。",
            rejected_message="声纹未通过，无法唤醒。",
            too_short_message="唤醒语音太短，声纹无法确认。",
        )

    def verify_speaker_audio(
        self,
        pcm: bytes,
        threshold: float | None = None,
    ) -> SpeakerVerificationResult:
        return self._verify_audio(
            pcm,
            threshold=threshold,
            accepted_message="说话人验证通过。",
            rejected_message="当前声音不是已录入说话人。",
            too_short_message="音频太短，无法确认说话人。",
        )

    def _verify_audio(
        self,
        pcm: bytes,
        accepted_message: str,
        rejected_message: str,
        too_short_message: str,
        threshold: float | None = None,
    ) -> SpeakerVerificationResult:
        profile = self._load_profile()
        if not profile or not profile.get("embedding"):
            return SpeakerVerificationResult(True, 1.0, self.DEFAULT_THRESHOLD, "尚未录入声纹，已允许唤醒。")
        if not profile.get("enabled"):
            return SpeakerVerificationResult(True, 1.0, self.DEFAULT_THRESHOLD, "声纹模式已关闭，已允许唤醒。")

        threshold_value = threshold if threshold is not None else profile.get("threshold")
        threshold_value = float(threshold_value or self.DEFAULT_THRESHOLD)
        if profile.get("engine") != self.ENGINE:
            return SpeakerVerificationResult(False, 0.0, threshold_value, "当前声纹档案来自旧算法，请重新录入声纹。")

        if len(pcm) < self.SAMPLE_RATE:
            return SpeakerVerificationResult(False, 0.0, threshold_value, too_short_message)

        reference = [float(value) for value in profile["embedding"]]
        try:
            current = self._extract_embedding(pcm)
        except RuntimeError as exc:
            return SpeakerVerificationResult(False, 0.0, threshold_value, str(exc))

        score = self._cosine_similarity(reference, current)
        if score >= threshold_value:
            return SpeakerVerificationResult(True, score, threshold_value, accepted_message)
        return SpeakerVerificationResult(False, score, threshold_value, rejected_message)

    def reset_profile(self) -> None:
        if self.profile_path.exists():
            self.profile_path.unlink()

    def _load_profile(self) -> dict | None:
        if not self.profile_path.exists():
            return None
        try:
            return json.loads(self.profile_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _write_profile(self, profile: dict) -> None:
        self.profile_path.write_text(
            json.dumps(profile, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _extract_embedding(self, pcm: bytes) -> list[float]:
        try:
            from resemblyzer import VoiceEncoder, preprocess_wav
            import numpy as np
        except ImportError as exc:
            raise RuntimeError("缺少 resemblyzer 依赖，请先运行 pip install -r requirements.txt。") from exc

        samples = self._pcm16_to_float_samples(pcm)
        if not samples:
            raise RuntimeError("录音为空，请重新录入。")

        waveform = np.asarray(samples, dtype=np.float32)
        processed = preprocess_wav(waveform, source_sr=self.SAMPLE_RATE)
        encoder = self._voice_encoder(VoiceEncoder)
        embedding = encoder.embed_utterance(processed)
        return [float(value) for value in embedding.tolist()]

    def _voice_encoder(self, encoder_class: Any) -> Any:
        if not hasattr(self, "_encoder"):
            self._encoder = encoder_class()
        return self._encoder

    def _pcm16_to_float_samples(self, pcm: bytes) -> list[float]:
        values = array("h")
        values.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
        return [max(-1.0, min(1.0, value / 32768)) for value in values]

    def _average_embeddings(self, embeddings: list[list[float]]) -> list[float]:
        width = min(len(embedding) for embedding in embeddings)
        averaged = [
            sum(embedding[index] for embedding in embeddings) / len(embeddings)
            for index in range(width)
        ]
        return self._normalize(averaged)

    def _normalize(self, values: list[float]) -> list[float]:
        magnitude = math.sqrt(sum(value * value for value in values))
        if magnitude <= 0:
            return [0.0 for _value in values]
        return [value / magnitude for value in values]

    def _cosine_similarity(self, left: list[float], right: list[float]) -> float:
        width = min(len(left), len(right))
        if width == 0:
            return 0.0
        return sum(left[index] * right[index] for index in range(width))
