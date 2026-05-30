from __future__ import annotations

from dataclasses import dataclass

from voice.speaker_verification import SpeakerVerificationService


@dataclass(frozen=True)
class SpeakerAudioGateConfig:
    enabled: bool = True
    threshold: float | None = None
    window_ms: int = 1200
    frame_ms: int = 30
    vad_aggressiveness: int = 2
    pre_roll_ms: int = 240
    speech_start_ms: int = 90
    speech_end_silence_ms: int = 480
    max_segment_ms: int = 8000


class SpeakerAudioGate:
    SAMPLE_RATE = 16000
    BYTES_PER_SAMPLE = 2

    def __init__(
        self,
        speaker_verification: SpeakerVerificationService | None,
        config: SpeakerAudioGateConfig | None = None,
    ) -> None:
        self.speaker_verification = speaker_verification
        self.config = self._normalize_config(config or SpeakerAudioGateConfig())
        self._frame_buffer = bytearray()
        self._pre_roll_frames: list[bytes] = []
        self._segment_frames: list[bytes] = []
        self._segment_started = False
        self._speech_run_ms = 0
        self._silence_run_ms = 0
        self._last_score: float | None = None
        self._profile_active = self._has_profile()
        self._vad = self._create_vad()

    @property
    def last_score(self) -> float | None:
        return self._last_score

    def configure(self, config: SpeakerAudioGateConfig) -> None:
        self.config = self._normalize_config(config)
        self._profile_active = self._has_profile()
        self._vad = self._create_vad()
        self.reset()

    def reset(self) -> None:
        self._frame_buffer.clear()
        self._pre_roll_frames.clear()
        self._segment_frames.clear()
        self._segment_started = False
        self._speech_run_ms = 0
        self._silence_run_ms = 0
        self._last_score = None

    def process(self, pcm: bytes, awake: bool) -> list[bytes]:
        if not pcm:
            return []
        if not self._active(awake):
            self.reset()
            return [pcm]

        outputs: list[bytes] = []
        self._frame_buffer.extend(pcm)
        frame_size = self._frame_size()

        while len(self._frame_buffer) >= frame_size:
            frame = bytes(self._frame_buffer[:frame_size])
            del self._frame_buffer[:frame_size]
            output = self._process_frame(frame)
            if output:
                outputs.append(output)

        return outputs

    def _active(self, awake: bool) -> bool:
        return (
            awake
            and self.config.enabled
            and self._profile_active
        )

    def _process_frame(self, frame: bytes) -> bytes | None:
        speech = self._is_speech(frame)
        if speech:
            self._speech_run_ms += self.config.frame_ms
            self._silence_run_ms = 0
        else:
            self._speech_run_ms = 0
            self._silence_run_ms += self.config.frame_ms

        if not self._segment_started:
            self._append_pre_roll(frame)
            if self._speech_run_ms >= self.config.speech_start_ms:
                self._segment_started = True
                self._segment_frames = self._pre_roll_frames.copy()
                self._pre_roll_frames.clear()
            return None

        self._segment_frames.append(frame)
        segment_ms = len(self._segment_frames) * self.config.frame_ms
        if self._silence_run_ms >= self.config.speech_end_silence_ms:
            return self._finish_segment()
        if segment_ms >= self.config.max_segment_ms:
            return self._finish_segment()
        return None

    def _append_pre_roll(self, frame: bytes) -> None:
        self._pre_roll_frames.append(frame)
        max_frames = max(1, self.config.pre_roll_ms // self.config.frame_ms)
        if len(self._pre_roll_frames) > max_frames:
            del self._pre_roll_frames[: len(self._pre_roll_frames) - max_frames]

    def _finish_segment(self) -> bytes | None:
        segment = b"".join(self._segment_frames)
        self._segment_frames.clear()
        self._segment_started = False
        self._speech_run_ms = 0
        self._silence_run_ms = 0
        self._pre_roll_frames.clear()
        if not segment:
            return None
        if self.speaker_verification is None:
            return segment
        verification_audio = self._verification_audio(segment)
        result = self.speaker_verification.verify_speaker_audio(
            verification_audio,
            threshold=self.config.threshold,
        )
        self._last_score = result.score
        if result.ok:
            return segment
        return b"\x00" * len(segment)

    def _verification_audio(self, segment: bytes) -> bytes:
        frame_size = self._frame_size()
        speech_frames: list[bytes] = []
        for index in range(0, len(segment) - frame_size + 1, frame_size):
            frame = segment[index : index + frame_size]
            if self._is_speech(frame):
                speech_frames.append(frame)
        audio = b"".join(speech_frames) or segment
        if len(audio) < SpeakerVerificationService.SAMPLE_RATE:
            audio += b"\x00" * (SpeakerVerificationService.SAMPLE_RATE - len(audio))
        max_bytes = self._bytes_for_ms(self.config.window_ms)
        if len(audio) <= max_bytes:
            return audio
        return audio[:max_bytes]

    def _is_speech(self, frame: bytes) -> bool:
        if self._vad is not None:
            return bool(self._vad.is_speech(frame, self.SAMPLE_RATE))

        samples = [
            int.from_bytes(frame[index : index + 2], "little", signed=True)
            for index in range(0, len(frame) - 1, 2)
        ]
        if not samples:
            return False
        average = sum(abs(sample) for sample in samples) / len(samples)
        return average > 500

    def _create_vad(self):
        try:
            import webrtcvad
        except ImportError:
            return None
        return webrtcvad.Vad(self.config.vad_aggressiveness)

    def _frame_size(self) -> int:
        return self._bytes_for_ms(self.config.frame_ms)

    def _bytes_for_ms(self, milliseconds: int) -> int:
        bytes_per_second = self.SAMPLE_RATE * self.BYTES_PER_SAMPLE
        return max(0, int(bytes_per_second * milliseconds / 1000))

    def _has_profile(self) -> bool:
        return self.speaker_verification is not None and self.speaker_verification.has_profile()

    def _normalize_config(self, config: SpeakerAudioGateConfig) -> SpeakerAudioGateConfig:
        return SpeakerAudioGateConfig(
            enabled=config.enabled,
            threshold=config.threshold,
            window_ms=max(700, config.window_ms),
            frame_ms=self._nearest_supported_frame_ms(config.frame_ms),
            vad_aggressiveness=max(0, min(3, config.vad_aggressiveness)),
            pre_roll_ms=max(0, config.pre_roll_ms),
            speech_start_ms=max(30, config.speech_start_ms),
            speech_end_silence_ms=max(180, config.speech_end_silence_ms),
            max_segment_ms=max(1200, config.max_segment_ms),
        )

    def _nearest_supported_frame_ms(self, frame_ms: int) -> int:
        return min((10, 20, 30), key=lambda value: abs(value - frame_ms))
