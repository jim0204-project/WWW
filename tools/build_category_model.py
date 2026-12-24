"""把本機的 OpenAI CLIP ViT-B/16 轉成本程式用的 ONNX，並算好各分類的文字特徵。

需要另一個裝有 torch 與 open_clip 的 Python（只有建立時需要，平常執行不需要）：
  python tools/build_category_model.py <ViT-B-16.pt> <輸出資料夾>
"""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import open_clip
import torch

SHA256 = "5806e77cd80f8b59890b7e101eabd078d9fb84e6937f9e85e4ecb61988df416f"    # OpenAI 官方檔案

try:
    import onnx  # noqa: F401
except ImportError:                                 # 沒裝 onnx 套件也能匯出：略過只處理自訂函式的步驟
    from torch.onnx._internal.torchscript_exporter import onnx_proto_utils
    onnx_proto_utils._add_onnxscript_fn = lambda model_bytes, custom_opsets: model_bytes
torch.backends.mha.set_fastpath_enabled(False)      # 快速路徑無法匯出成 ONNX
src, out = Path(sys.argv[1]), Path(sys.argv[2])
if hashlib.sha256(src.read_bytes()).hexdigest() != SHA256:
    sys.exit("模型檔與官方版本不符，停止")
sd = torch.jit.load(str(src), map_location="cpu").eval().state_dict()
model = open_clip.create_model("ViT-B-16-quickgelu", pretrained=None, device="cpu").eval()
own = model.state_dict()
model.load_state_dict({k: v.float() if v.is_floating_point() else v for k, v in sd.items() if k in own}, strict=True)


class Visual(torch.nn.Module):
    def __init__(self, m):
        super().__init__()
        self.m = m

    def forward(self, x):
        return torch.nn.functional.normalize(self.m.encode_image(x), dim=-1)


vis = Visual(model)
if "--text-only" not in sys.argv:
    x = torch.randn(2, 3, 224, 224)
    with torch.no_grad():
        torch.onnx.export(vis, x, str(out / "clip_vitb16_visual.onnx"), dynamo=False, opset_version=17,
                          input_names=["image"], output_names=["emb"],
                          dynamic_axes={"image": {0: "n"}, "emb": {0: "n"}})
        np.savez(out / "ref.npz", x=x.numpy(), y=vis(x).numpy())

prompts = json.loads((Path(__file__).parent / "category_prompts.json").read_text(encoding="utf-8"))
tok = open_clip.get_tokenizer("ViT-B-16-quickgelu")
keys, embs = [], []
with torch.no_grad():
    for key, texts in prompts.items():
        for t in texts:
            keys.append(key)
            embs.append(torch.nn.functional.normalize(model.encode_text(tok([t])), dim=-1)[0].numpy())
np.savez(out / "category_text.npz", keys=np.array(keys), emb=np.stack(embs).astype(np.float32))
print(len(prompts), "類", len(keys), "句")
