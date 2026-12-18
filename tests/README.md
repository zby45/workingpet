# tests/ —— WorkingPet 回归测试

历史根目录下的 `test_*.py` 统一归档于此。每个可直接运行的脚本已在文件头部把项目根加入 `sys.path`。

## 运行方式

推荐在项目根目录执行：

```powershell
# 1) 一键脚本（自动设置 WORKPET_FS_MODE=sandbox，逐个运行并汇总）
python scripts/run_tests.py

# 2) 单个脚本
$env:WORKPET_FS_MODE = "sandbox"
python tests/test_agent.py
```

> 直接运行单个脚本前建议显式设置 `WORKPET_FS_MODE=sandbox`，避免在真实文件模式下执行文件整理类用例。
>
> 这些测试大多是脚本式断言并会在导入结束时调用 `sys.exit()`，因此推荐使用 `scripts/run_tests.py` 以独立子进程运行；直接执行 `pytest tests/` 可能在收集阶段触发 `SystemExit`。

## GUI 用例

`test_face.py`、`test_pet_character.py` 依赖 PySide6；在未安装 PySide6 的后端测试环境（如 brain）中会被跳过，需在桌面环境（如 base）运行。

## 说明

- 测试默认使用 `demo_data/` 下的沙盒桌面 / 下载 / 文档目录，不触碰真实用户目录。
- `test_rollback.py`、`test_agent.py` 等会重建 `demo_data/`，属正常现象。
