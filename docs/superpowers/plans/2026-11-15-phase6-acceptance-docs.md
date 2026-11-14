# TechArticleTranslator Phase 6 实施计划(完整测试与交付)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 补齐需求 十八/19 系列剩余异常测试;补 UI 图片模式到导出;产出安装/使用/配置/故障排查与数据库/流水线/测试/开发计划文档;对照 19.7 最终验收清单逐项核验并输出验收报告。

**Architecture:** 无新功能模块;仅补测试、小接线与文档。

**Spec:** `需求.txt` 十八/十九/二十/二十二。

## Global Constraints
- 磁盘空间不足无法真实模拟 → 以"导出写盘抛 OSError"等价模拟并在验收报告注明(18 项中唯一模拟项)。
- 文档必须与当前实现一致(命令、路径、退出码逐字核对)。
- 19.7 清单逐项给出证据(测试名/命令输出)。

## 任务

### T1: 异常测试补全 + UI 图片模式接线
**Files:** `tests/unit/export/test_export_failure.py`(新)、`tests/unit/providers/test_openai_provider.py` 补 500、`ui/services/app_service.py`(export_article 尊重 image_mode 设置)、`ui/pages/new_translation_page.py`(开始时保存 image_mode 设置);Test `tests/unit/ui/test_image_mode_setting.py`
**要点:** ①monkeypatch Path.write_text 抛 OSError → export 返回 md_path None 且不崩溃;②respx 500 → ProviderError UNKNOWN(有限重试后 fail);③UI 选"下载到本地"→ settings["image_mode"]="download";④export_article 在 image_mode=download 时调用 download_remote_images(可用 monkeypatch 断言调用)。
- [ ] RED→GREEN→commit `test: remaining exception scenarios and ui image mode`。

### T2: live 深度冒烟(可选执行)
**Files:** `tests/live/test_deepseek_e2e.py`:`@pytest.mark.live` 翻译小文档全链路(translate --no-db --provider deepseek)。
- [ ] 默认 skip;提交 `test: deepseek live e2e smoke`。

### T3: 文档交付
**Files:** `docs/installation.md`、`docs/usage.md`、`docs/configuration.md`、`docs/troubleshooting.md`、`docs/database.md`、`docs/translation_pipeline.md`、`docs/testing.md`、`docs/development_plan.md`(后四者精简),README 链接。
- [ ] 内容与实现核对(命令逐条可执行)→ commit `docs: install usage configuration troubleshooting`。

### T4: 最终验收报告 + 全量回归
**Files:** `docs/acceptance_report.md`(19.7 逐项+证据+未模拟项说明)
- [ ] `uv run pytest` 全绿;live 收集正常;报告生成;commit `docs: final acceptance report`。

## Self-Review
- 覆盖:十八(18 项:17 真实测试+1 等价模拟)、19.7(T4)、文档八篇(T3)。
