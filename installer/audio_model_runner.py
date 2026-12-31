"""Runs only inside the optional isolated Torch environment. No network during inference."""
import json,sys,wave
from pathlib import Path
MODEL="MIT/ast-finetuned-audioset-10-10-0.4593"
def write_result(path,device,rows):
    """Atomic incremental result, readable while inference is running."""
    path=Path(path);tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"device":device,"rows":rows},allow_nan=False),encoding="utf-8")
    tmp.replace(path)

def main():
    import numpy as np
    import torch
    from transformers import AutoFeatureExtractor, ASTForAudioClassification
    mode=sys.argv[1];folder=Path(sys.argv[2])
    if mode=="install":
        extractor=AutoFeatureExtractor.from_pretrained(MODEL,trust_remote_code=False)
        model=ASTForAudioClassification.from_pretrained(MODEL,use_safetensors=True,trust_remote_code=False)
        folder.mkdir(parents=True,exist_ok=True)
        extractor.save_pretrained(folder);model.save_pretrained(folder,safe_serialization=True)
        return
    spec=json.loads(Path(sys.argv[3]).read_text(encoding="utf-8"))
    extractor=AutoFeatureExtractor.from_pretrained(folder,local_files_only=True,trust_remote_code=False)
    model=ASTForAudioClassification.from_pretrained(folder,local_files_only=True,use_safetensors=True,trust_remote_code=False).eval()
    wanted=spec["device"];device="cuda" if wanted!="cpu" and torch.cuda.is_available() else "cpu"
    def infer(x):
        batch=extractor(x,sampling_rate=16000,return_tensors="pt")
        with torch.inference_mode():return model(**{k:v.to(device) for k,v in batch.items()}).logits.sigmoid().cpu().numpy()
    try:model.to(device)
    except RuntimeError:
        device="cpu";model.to(device)
    rows=[]
    for item in spec["windows"]:
        with wave.open(item["path"],"rb") as f:
            if f.getframerate()!=16000 or f.getnchannels()!=1 or f.getsampwidth()!=2:raise ValueError("Expected 16 kHz mono PCM")
            x=np.frombuffer(f.readframes(f.getnframes()),dtype="<i2").astype(np.float32)/32768
        try:probs=infer(x)
        except RuntimeError:
            if device!="cuda":raise
            device="cpu";model.to(device);probs=infer(x)
        labels={str(model.config.id2label[i]):float(p) for i,p in enumerate(probs[0]) if p>=.15}
        rows.append({"time":item["time"],"labels":labels})
        write_result(spec["result"],device,rows)
    write_result(spec["result"],device,rows)
if __name__=="__main__":main()
