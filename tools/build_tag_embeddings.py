"""Offline, dev-box only: embed the taxonomy prompts with the CLIP ViT-B/32 *text* encoder
(Xenova ONNX export, same model family as the runtime vision encoder) and save the
L2-normalised, prompt-averaged vectors to dealsniper/assets/clip_tags.npz (float16).
Render never loads the text model: zero-shot tagging is one 512xN matrix multiply.

    pip install tokenizers onnxruntime numpy
    curl -L -o text_model.onnx https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/text_model.onnx
    curl -L -o tokenizer.json https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/tokenizer.json
    python tools/build_tag_embeddings.py --model text_model.onnx --tokenizer tokenizer.json
"""
import argparse, os, sys
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dealsniper import taxonomy  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="/workspace/deal-sniper-tools/text_model.onnx")
    ap.add_argument("--tokenizer", default="/workspace/deal-sniper-tools/tokenizer.json")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(taxonomy.__file__), "assets", "clip_tags.npz"))
    a = ap.parse_args()
    import onnxruntime as ort
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(a.tokenizer)
    tok.no_padding()
    sess = ort.InferenceSession(a.model, providers=["CPUExecutionProvider"])

    def emb(text):
        ids = tok.encode(text).ids[:77]
        v = sess.run(None, {"input_ids": np.array([ids], dtype=np.int64)})[0][0]
        return v / np.linalg.norm(v)

    groups, labels, vecs = [], [], []
    for g, label, prompts in taxonomy.label_prompts():
        v = np.mean([emb(p) for p in prompts], 0)
        groups.append(g)
        labels.append(label)
        vecs.append(v / np.linalg.norm(v))
    np.savez_compressed(a.out, groups=np.array(groups), labels=np.array(labels),
                        emb=np.stack(vecs).astype(np.float16))
    print(f"wrote {len(labels)} labels to {a.out} ({os.path.getsize(a.out)//1024} KB)")


if __name__ == "__main__":
    main()
