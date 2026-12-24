# 用本機的 CLIP 文字模型算「真人 / 非真人」句子的特徵
import sys,torch,open_clip,numpy as np
sd=torch.jit.load(sys.argv[1],map_location='cpu').eval().state_dict()
m=open_clip.create_model('ViT-B-16-quickgelu',pretrained=None,device='cpu').eval(); own=m.state_dict()
m.load_state_dict({k:v.float() if v.is_floating_point() else v for k,v in sd.items() if k in own},strict=True)
P={'human':['a close-up photo of a real person\'s face','a photo of a man\'s face','a photo of a woman\'s face','a photo of a baby\'s face','a photo of a child\'s face','a photo of an elderly person\'s face','a blurry photo of a person\'s face','a photo of a person wearing glasses','a photo of a person wearing a hat','a photo of a person wearing a face mask','a dark photo of a person\'s face','a side profile photo of a person','a photo of the back of a person\'s head','a black and white photo of a person','a photo of a sleeping baby'],
'fake':['a cartoon character','an anime character face','a manga drawing of a face','a drawing of a face','a painting of a face','a comic book superhero','a statue of a deity','a chinese temple god statue','a buddha statue','a stone sculpture of a face','a plastic toy figure','a doll face','a mascot costume','a stuffed animal','a monkey','a panda','a dog','a cat','an animal face','a mask','a mannequin head','a puppet','an emoji','a cartoon sticker','a wooden carved face','a clown statue','a figurine'],
'none':['a photo of an object','a blurry texture','a pattern','a photo of food','a photo of leaves','a photo of a hand','a photo of clothes','text on a sign','a photo of a wall','a car wheel']}
tok=open_clip.get_tokenizer('ViT-B-16-quickgelu'); K=[];E=[]
with torch.no_grad():
    for k,ts in P.items():
        for t in ts: K.append(k);E.append(torch.nn.functional.normalize(m.encode_text(tok([t])),dim=-1)[0].numpy())
np.savez(sys.argv[2],keys=np.array(K),emb=np.stack(E).astype(np.float32),text=np.array([t for v in P.values() for t in v])); print(len(K))
