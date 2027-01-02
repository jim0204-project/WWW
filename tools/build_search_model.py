"""從 OpenAI CLIP ViT-B/16 官方檔轉出搜尋用的完整文字模型（安裝檔下載的是精簡版，這個比較準）。

需要另一個裝有 torch 的 Python（只有建立時需要）：
  python tools/build_search_model.py <ViT-B-16.pt> <輸出檔.onnx>
"""
import hashlib
import sys
from pathlib import Path

import torch
import torch.nn.functional as F

SHA256 = "5806e77cd80f8b59890b7e101eabd078d9fb84e6937f9e85e4ecb61988df416f"    # OpenAI 官方檔案
try:
    import onnx  # noqa: F401
except ImportError:                                 # 沒裝 onnx 套件也能匯出
    from torch.onnx._internal.torchscript_exporter import onnx_proto_utils
    onnx_proto_utils._add_onnxscript_fn = lambda model_bytes, custom_opsets: model_bytes

src = Path(sys.argv[1])
if hashlib.sha256(src.read_bytes()).hexdigest() != SHA256:
    sys.exit("模型檔與官方版本不符，停止")
W = {k: v.float() for k, v in torch.jit.load(str(src), map_location="cpu").state_dict().items()
     if not k.startswith("visual.") and v.is_floating_point()}


class Text(torch.nn.Module):
    def __init__(self):
        super().__init__()
        for k, v in W.items():
            self.register_buffer(k.replace(".", "_"), v)

    def forward(self, ids):
        g = lambda k: getattr(self, k.replace(".", "_"))                 # noqa: E731
        x = g("token_embedding.weight")[ids] + g("positional_embedding")
        mask = torch.full((77, 77), float("-inf")).triu(1)
        for i in range(12):
            p = f"transformer.resblocks.{i}."
            y = F.layer_norm(x, (512,), g(p + "ln_1.weight"), g(p + "ln_1.bias"))
            q, k, v = (F.linear(y, g(p + "attn.in_proj_weight"), g(p + "attn.in_proj_bias")).view(-1, 77, 3, 8, 64).permute(2, 0, 3, 1, 4))
            a = (q @ k.transpose(-1, -2) / 8 + mask).softmax(-1) @ v
            x = x + F.linear(a.transpose(1, 2).reshape(-1, 77, 512), g(p + "attn.out_proj.weight"), g(p + "attn.out_proj.bias"))
            y = F.linear(F.layer_norm(x, (512,), g(p + "ln_2.weight"), g(p + "ln_2.bias")), g(p + "mlp.c_fc.weight"), g(p + "mlp.c_fc.bias"))
            x = x + F.linear(y * torch.sigmoid(1.702 * y), g(p + "mlp.c_proj.weight"), g(p + "mlp.c_proj.bias"))
        x = F.layer_norm(x, (512,), g("ln_final.weight"), g("ln_final.bias"))
        end = ids.argmax(-1, keepdim=True).unsqueeze(-1).expand(-1, 1, 512)
        return x.gather(1, end).squeeze(1) @ g("text_projection")


with torch.no_grad():
    torch.onnx.export(Text().eval(), torch.zeros(1, 77, dtype=torch.int64), sys.argv[2], dynamo=False, opset_version=17,
                      input_names=["input_ids"], output_names=["text_embeds"])
