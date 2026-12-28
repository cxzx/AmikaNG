# 把百度网盘默认下载目录里“要读的正文资料”移到 D:\AmikaNG\data\refs\baidu
$ErrorActionPreference = 'Stop'
$src = 'D:\BaiduNetdiskDownload'
$dst = 'D:\AmikaNG\data\refs\baidu'
New-Item -ItemType Directory -Force -Path $dst, "$dst\方法速查" | Out-Null

$move = @(
    @{ p = "$src\【019】大模型资料\大模型资料\大规模语言模型：从理论到实践.pdf"; n = '大规模语言模型 从理论到实践.pdf' },
    @{ p = "$src\【019】大模型资料\大模型资料\从零开始大模型开发与微调基于PyTorch与ChatGLM.pdf"; n = '从零开始大模型开发与微调.pdf' },
    @{ p = "$src\【019】大模型资料\大模型资料\Transformer 模型详解.pdf"; n = 'Transformer 模型详解.pdf' },
    @{ p = "$src\【019】大模型资料\大模型资料\7种大模型微调方法.pdf"; n = '7种大模型微调方法.pdf' },
    @{ p = "$src\【019】大模型资料\大模型资料\多轮对话中让AI保持长期记忆的8种优化方式篇.pdf"; n = '多轮对话长期记忆8种优化方式.pdf' },
    @{ p = "$src\【019】大模型资料\大模型资料\大模型 RAG 经验面.pdf"; n = '大模型 RAG 经验面.pdf' },
    @{ p = "$src\【019】大模型资料\大语言模型基础与实践学习笔记.pdf"; n = '大语言模型基础与实践学习笔记.pdf' },
    @{ p = "$src\【019】大模型资料\大模型资料\电子书\动手做AI Agent .pdf"; n = '动手做AI Agent.pdf' },
    @{ p = "$src\【019】大模型资料\大模型资料\电子书\自然语言处理白皮书&发展现状.pdf"; n = '自然语言处理白皮书与发展现状.pdf' },
    @{ p = "$src\【019】大模型资料\大模型资料\电子书\大模型应用开发极简入门：基于+GPT-4+和+ChatGPT.pdf"; n = '大模型应用开发极简入门.pdf' },
    @{ p = "$src\多模态大模型：从理论到实践\多模态大模型：从理论到实践.pdf"; n = '多模态大模型 从理论到实践.pdf' },
    @{ p = "$src\BK53行业大模型解决方案、大模型基座平台、模型训练平台、大模型安全\AI中台白皮书.pdf"; n = 'AI中台白皮书.pdf' },
    @{ p = "$src\BK53行业大模型解决方案、大模型基座平台、模型训练平台、大模型安全\预训练大模型.pdf"; n = '预训练大模型.pdf' },
    @{ p = "$src\BK53行业大模型解决方案、大模型基座平台、模型训练平台、大模型安全\大模型训练数据白皮书全本.pdf"; n = '大模型训练数据白皮书.pdf' },
    @{ p = "$src\BK53行业大模型解决方案、大模型基座平台、模型训练平台、大模型安全\模型引擎平台设计.pdf"; n = '模型引擎平台设计.pdf' }
)

foreach ($item in $move) {
    if (Test-Path -LiteralPath $item.p) {
        $t = Join-Path $dst $item.n
        if (Test-Path -LiteralPath $t) { Remove-Item -LiteralPath $t -Force }
        Move-Item -LiteralPath $item.p -Destination $t -Force
        "移动 $($item.n)"
    } else {
        "缺件 $($item.p)"
    }
}

# 方法速查：从 LLM 大模型场景题里挑与我们待办直接对应的短篇
$sub = @('25-Graph RAG', '26-大模型（LLMs）参数高效微调', '29-LoRA 系列篇', '21-RAG（Retrieval-Augmented Generation）评测面',
    '52-图解分布式训练（八）', '55-大模型（LLMs）agent 面', '69-大模型幻觉', '70-大模型的幻觉问题篇', '71-如何缓解大模型幻觉',
    '80-MOE', '81-大模型蒸馏篇', '35-大模型（LLMs）评测面', '43-显存优化策略篇', '22-检索增强生成(RAG) 优化策略篇')
$scene = "$src\【019】大模型资料\大模型资料\LLM大模型场景题"
if (Test-Path -LiteralPath $scene) {
    Get-ChildItem -LiteralPath $scene -File -Filter *.pdf | Where-Object {
        $n = $_.Name
        ($sub | Where-Object { $n -like "$_*" }) -and ($n -notlike '*(1)*')
    } | ForEach-Object {
        $t = Join-Path "$dst\方法速查" $_.Name
        Move-Item -LiteralPath $_.FullName -Destination $t -Force
        "速查 $($_.Name)"
    }
}

"--- 落地清单 ---"
Get-ChildItem $dst -Recurse -File | Sort-Object FullName |
    Select-Object @{n = 'MB'; e = { [math]::Round($_.Length / 1MB, 1) } }, @{n = '相对'; e = { $_.FullName.Replace("$dst\", '') } } |
    Format-Table -Auto -Wrap | Out-String -Width 120
"合计 $([math]::Round((Get-ChildItem $dst -Recurse -File | Measure-Object Length -Sum).Sum/1MB,1))MB"