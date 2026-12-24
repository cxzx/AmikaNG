### cell 1 (code)
```python
# 1) 环境：Colab py3.13 上仓库原生 requirements 装不上（av==12 无轮子/build 失败；自带 torchvision 缺 write_video）
#    这里改成：钉 torch 2.6.0 + torchvision 0.21.0(cu124)，跳过 av / flash-attn
!nvidia-smi --query-gpu=name,memory.total --format=csv
!pip -q install torch==2.6.0 torchvision==0.21.0 --index-url https://download.pytorch.org/whl/cu124 2>&1 | tail -3
!pip -q install transformers==4.41.0 diffusers==0.35.1 einops==0.8.0 loguru==0.7.2 ftfy==6.2.0 imageio==2.37.0 imageio-ffmpeg==0.6.0 opencv-python-headless psutil==6.0.0 accelerate sentencepiece 2>&1 | tail -4
!git clone --depth 1 https://github.com/meituan-longcat/LongCat-Video.git /content/longcat 2>&1 | tail -1
!python -c "import torch,torchvision;from torchvision.io import write_video;print('ENV_OK',torch.__version__,torchvision.__version__,torch.cuda.is_available())"
```

### cell 2 (code)
```python
# 2) 权重（公开可下，MIT）。只下主模型 t2v 需要的子目录，避免把 avatar 全套拉满 236G 盘
!pip -q install "huggingface_hub[cli]" 2>&1 | tail -2
!mkdir -p /content/weights/LongCat-Video
!huggingface-cli download meituan-longcat/LongCat-Video --local-dir /content/weights/LongCat-Video 2>&1 | tail -5
!du -sh /content/weights/LongCat-Video; ls /content/weights/LongCat-Video; df -h /content | tail -1
```

### cell 3 (code)
```python
%%writefile /content/t2v480.py
import os, sys, time, json, threading, subprocess, datetime
import numpy as np, torch, torch.distributed as dist
from transformers import AutoTokenizer, UMT5EncoderModel
from torchvision.io import write_video
from longcat_video.pipeline_longcat_video import LongCatVideoPipeline
from longcat_video.modules.scheduling_flow_match_euler_discrete import FlowMatchEulerDiscreteScheduler
from longcat_video.modules.autoencoder_kl_wan import AutoencoderKLWan
from longcat_video.modules.longcat_video_dit import LongCatVideoTransformer3DModel
from longcat_video.context_parallel import context_parallel_util
from longcat_video.context_parallel.context_parallel_util import init_context_parallel

CKPT = os.environ.get('CKPT', '/content/weights/LongCat-Video')
OUT = os.environ.get('OUT', '/content/output_t2v_480p.mp4')
PROMPT = os.environ.get('PROMPT', 'A graceful young woman in flowing cyan-and-gold traditional Chinese robes walks slowly through a misty bamboo forest, long hair drifting in the wind, cinematic slow push-in, volumetric light')
STEPS = int(os.environ.get('STEPS', '50'))

rank = int(os.environ.get('RANK', '0'))
torch.cuda.set_device(0)
dist.init_process_group(backend='nccl', timeout=datetime.timedelta(seconds=3600))
init_context_parallel(context_parallel_size=1, global_rank=rank, world_size=1)
cp_split_hw = context_parallel_util.get_optimal_split(context_parallel_util.get_cp_size())

peak = {'mb': 0}
def _s():
    while True:
        try:
            o = subprocess.run(['nvidia-smi','--query-gpu=memory.used','--format=csv,noheader,nounits'], capture_output=True, text=True, timeout=10).stdout
            peak['mb'] = max(peak['mb'], int(o.strip().splitlines()[0]))
        except Exception:
            pass
        time.sleep(2)
threading.Thread(target=_s, daemon=True).start()

t0 = time.time()
tok = AutoTokenizer.from_pretrained(CKPT, subfolder='tokenizer', torch_dtype=torch.bfloat16)
te = UMT5EncoderModel.from_pretrained(CKPT, subfolder='text_encoder', torch_dtype=torch.bfloat16)
vae = AutoencoderKLWan.from_pretrained(CKPT, subfolder='vae', torch_dtype=torch.bfloat16)
sched = FlowMatchEulerDiscreteScheduler.from_pretrained(CKPT, subfolder='scheduler', torch_dtype=torch.bfloat16)
dit = LongCatVideoTransformer3DModel.from_pretrained(CKPT, subfolder='dit', cp_split_hw=cp_split_hw, torch_dtype=torch.bfloat16)
pipe = LongCatVideoPipeline(tokenizer=tok, text_encoder=te, vae=vae, scheduler=sched, dit=dit)
pipe.to(0)
load_s = time.time() - t0
print('LOADED', round(load_s,1), 's  VRAM', peak['mb'], 'MB', flush=True)

g = torch.Generator(device=0); g.manual_seed(42)
t1 = time.time()
out = pipe.generate_t2v(prompt=PROMPT, height=480, width=832, num_frames=93, num_inference_steps=STEPS, guidance_scale=4.0, generator=g)[0]
gen_s = time.time() - t1
arr = (torch.from_numpy(np.array(out)) * 255).clamp(0, 255).to(torch.uint8)
write_video(OUT, arr, fps=15, video_codec='libx264', options={'crf': '18'})
rep = {'gpu': torch.cuda.get_device_name(0), 'vram_gb': round(torch.cuda.get_device_properties(0).total_memory/1024**3,1), 'load_s': round(load_s,1), 'gen_s': round(gen_s,1), 'steps': STEPS, 'peak_vram_mb': peak['mb'], 'out': OUT, 'size_mb': round(os.path.getsize(OUT)/1024**2,1)}
print('REPORT ' + json.dumps(rep), flush=True)
```

### cell 4 (code)
```python
# 3) 480p 单条：50 步 bf16 直面 24G 上限；OOM 就是最关键的实测结论
!cd /content/longcat && PYTHONPATH=/content/longcat timeout 5400 torchrun --nproc_per_node=1 --master_port=29511 /content/t2v480.py 2>&1 | grep -Ei 'LOADED|REPORT|out of memory|CUDA|error|Traceback' | tail -25
```