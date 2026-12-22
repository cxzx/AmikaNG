## 动机

<!-- 为什么需要这个改动 -->

## 改动内容

<!-- 做了什么，涉及哪些模块 -->

## 验证

- [ ] `python -m compileall amika_ng` 通过
- [ ] `python -m pytest tests/test_architecture_audit.py -q` 通过
- [ ] 新增/回归测试已附：`python -m pytest tests/<file> -q`

## 约束自查

- [ ] 主核顶层文件数未增加（新能力进 tools/）
- [ ] 未提交隐私数据 / 密钥 / 安装包 / 视频
- [ ] AI 素材合规标识未抹除