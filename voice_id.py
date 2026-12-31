"""Tells the user's voice from others. Everything stays on this PC: my_voice.npz is numbers, not a recording.
The recogniser is the speaker part of the Qwen3-TTS model already installed for Voicebox (Apache 2.0), kept in voice_id.onnx.
If that file is lost: python voice_id.py --build"""
import os, pathlib, sys
import numpy as np

HERE = pathlib.Path(__file__).parent
MODEL, SPACE, MINE = HERE / "voice_id.onnx", HERE / "voice_space.npz", HERE / "my_voice.npz"
RATE, N, HOP = 24000, 1024, 256


def mel_bank():
    """128 slaney mel bands, 0 to 12 kHz."""
    knee, step = 1000 / (200 / 3), np.log(6.4) / 27
    to_mel = lambda f: f / (200 / 3) if f < 1000 else knee + np.log(f / 1000) / step
    m = np.linspace(0, to_mel(RATE / 2), 130)
    hz = np.where(m < knee, m * 200 / 3, 1000 * np.exp(step * (m - knee)))
    bins, gap = np.linspace(0, RATE / 2, N // 2 + 1), np.diff(hz)
    ramps = hz[:, None] - bins
    return np.maximum(0, np.minimum(-ramps[:-2] / gap[:-1, None], ramps[2:] / gap[1:, None])) * (2 / (hz[2:] - hz[:-2]))[:, None]


class VoiceId:
    def __init__(self):
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.intra_op_num_threads = 4
        self.net = ort.InferenceSession(str(MODEL), o, providers=["CPUExecutionProvider"])
        self.bank, self.window = mel_bank().astype(np.float32), np.hanning(N + 1)[:-1].astype(np.float32)
        with np.load(SPACE) as f:                          # what all voices share, measured on ten people in four simulated rooms; without it everyone scores 0.97
            self.mean, self.axes, self.gain = (f[x].astype(np.float32) for x in ("mean", "axes", "gain"))
        self.mine, self.limit, self.more = None, 1.0, np.zeros((0, 1024), np.float32)     # more: his sentences since the lesson
        if MINE.exists():
            with np.load(MINE) as f:
                self.mine, self.limit = f["mine"], min(0.32, float(f["limit"]))
                self.more = f["more"] if "more" in f else self.more

    def print_of(self, audio, rate=16000, placed=True):
        """1024 numbers that describe who is speaking. Silence is cut out first."""
        audio = np.asarray(audio, np.float32)
        step = rate // 50
        rows = audio[:len(audio) // step * step].reshape(-1, step)
        loud = np.sqrt((rows ** 2).mean(1))
        audio = rows[loud > max(0.12 * np.percentile(loud, 95), 1e-4)].ravel()
        if len(audio) < rate * 0.5:
            return None                                    # too short to say who it was
        self.seconds = len(audio) / rate
        audio = audio / np.sqrt((audio ** 2).mean()) * 0.06
        audio = np.interp(np.arange(int(len(audio) * RATE / rate)) * rate / RATE, np.arange(len(audio)), audio).astype(np.float32)
        audio = np.pad(audio, (N - HOP) // 2, mode="reflect")
        frames = np.lib.stride_tricks.sliding_window_view(audio, N)[::HOP] * self.window
        mel = np.log(np.maximum(np.sqrt(np.abs(np.fft.rfft(frames)) ** 2 + 1e-9) @ self.bank.T, 1e-5)).astype(np.float32)
        v = self.net.run(None, {"mel": mel[None]})[0].ravel()
        return self.place(v) if placed else v

    def place(self, v):
        """Take out what all voices share, and play down what changes within one voice."""
        v = v - self.mean
        v = v + ((v @ self.axes.T) * self.gain) @ self.axes
        return v / np.linalg.norm(v)

    def judge(self, audio):
        """(score, limit): how much this sounds like the user, and what it takes. (None, None) if unknown.
        One word says less about a voice than a sentence, so it needs less. Sentences that are surely the user's are
        learned too, which keeps up with another room, distance or mood."""
        v = self.print_of(audio) if self.mine is not None else None
        if v is None:
            return None, None
        score = float(np.sort(np.concatenate([self.mine, self.more]) @ v)[-3:].mean())
        limit = self.limit - 0.12 * float(np.clip(2 - self.seconds, 0, 1))
        if self.seconds > 1.2 and float(np.sort(self.mine @ v)[-3:].mean()) > self.limit + 0.15:      # against the lesson itself, so it cannot drift
            self.more = np.concatenate([self.more, v[None]])[-20:]
            self.keep()
        return score, limit

    def keep(self):
        new = MINE.with_name("my_voice.new.npz")
        np.savez(new, mine=self.mine, limit=self.limit, more=self.more)
        os.replace(new, MINE)

    def learn(self, clips):
        """Keep the voice in these clips as the user's. False if they do not sound like one person."""
        v = [self.print_of(c) for c in clips]
        v = np.array([x for x in v if x is not None])
        if len(v) < 4:
            return False
        own = [float(np.sort(np.delete(v, i, 0) @ v[i])[-3:].mean()) for i in range(len(v))]
        if min(own) < SAME:
            return False
        self.mine, self.limit = v, max(0.25, min(0.32, min(own) - 0.1))      # leans towards never ignoring the user
        self.more = self.more[:0]
        self.keep()
        return True

    def forget(self):
        self.mine, self.more = None, self.more[:0]
        MINE.unlink(missing_ok=True)


SAME = 0.3                                                 # ten people, 3 s clips, one shared microphone: at 0.34 it missed 3% of their own and let in 15% of others


def build():
    import torch
    from safetensors import safe_open
    from transformers.models.qwen2_5_omni.configuration_qwen2_5_omni import Qwen2_5OmniDiTConfig
    from transformers.models.qwen2_5_omni.modeling_qwen2_5_omni import ECAPA_TimeDelayNet
    f = next((pathlib.Path.home() / ".cache/huggingface/hub/models--Qwen--Qwen3-TTS-12Hz-0.6B-Base/snapshots").glob("*/model.safetensors"))
    with safe_open(str(f), "pt") as s:
        weights = {k[16:]: s.get_tensor(k).float() for k in s.keys() if k.startswith("speaker_encoder.")}
    c = Qwen2_5OmniDiTConfig(mel_dim=128, enc_dim=1024, enc_channels=[512, 512, 512, 512, 1536], enc_kernel_sizes=[5, 3, 3, 3, 1],
                             enc_dilations=[1, 2, 3, 4, 1], enc_attention_channels=128, enc_res2net_scale=8, enc_se_channels=128)
    net = ECAPA_TimeDelayNet(c)
    net.load_state_dict(weights)
    net.eval()
    from torch.onnx._internal.torchscript_exporter import onnx_proto_utils
    onnx_proto_utils._add_onnxscript_fn = lambda proto, *_: proto      # only for custom functions, which this net has none of
    torch.onnx.export(net, (torch.zeros(1, 200, 128),), str(MODEL), input_names=["mel"], output_names=["voice"],
                      dynamic_axes={"mel": {1: "time"}}, dynamo=False, opset_version=17)
    x = torch.randn(1, 333, 128)
    import onnxruntime as ort
    out = ort.InferenceSession(str(MODEL), providers=["CPUExecutionProvider"]).run(None, {"mel": x.numpy()})[0].ravel()
    print("built", MODEL.stat().st_size // 2**20, "MB, largest difference from the original", float(abs(out - net(x).detach().numpy().ravel()).max()))


if __name__ == "__main__" and "--build" in sys.argv:
    build()
