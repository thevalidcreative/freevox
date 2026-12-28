"""Text translation between the dubbing languages (M2M100 418M)."""
import json

from .. import config
from .runtime import once, path, slot

DIR = "m2m100-418m/"


@once
def _model():
    import ctranslate2
    import sentencepiece
    path(DIR + "model.bin")
    langs = {t.strip("_") for t in json.load(open(path(DIR + "shared_vocabulary.json"), encoding="utf8")) if t.startswith("__") and t.endswith("__")}
    return (ctranslate2.Translator(path(DIR), device="cpu", intra_threads=config.THREADS),
            sentencepiece.SentencePieceProcessor(path(DIR + "sentencepiece.bpe.model")), langs)


def supports(source: str, target: str) -> bool:
    return {source, target} <= _model()[2]


def translate(lines: list[str], source: str, target: str, progress=lambda p: None) -> list[str]:
    model, sp, _ = _model()
    out: list[str] = []
    for i in range(0, len(lines), 8):
        batch = lines[i:i + 8]
        with slot:
            r = model.translate_batch([[f"__{source}__", *sp.encode(t, out_type=str)[:400], "</s>"] for t in batch],
                                      target_prefix=[[f"__{target}__"]] * len(batch), beam_size=4, max_decoding_length=256, no_repeat_ngram_size=4)
        out += [sp.decode(x.hypotheses[0][1:]).strip() for x in r]
        progress(len(out) / len(lines))
    return out
