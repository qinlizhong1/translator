# TechArticleTranslator Phase 5 实施计划(多模型 + Web 输入 + 资源下载 + ZIP)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 落地需求 四.3(URL 提取 + SSRF 防护)、11.2-B(远程图片下载并改写相对路径)、16.3(ZIP)、Phase 5 清单(DeepSeek/GLM 独立 Provider、HTML 导入);UI/CLI 全接线。

**Architecture:** 新增 `resources/net_guard.py`(共享 SSRF/体积/超时/重定向守卫)、`parsers/webpage_extractor.py`(Trafilatura→Markdown)、`parsers/html_parser.py`(本地 HTML→Markdown)、`providers/deepseek_provider.py`/`glm_provider.py`(OpenAI 兼容子类)、`export/zip_exporter.py`;ImageManager 扩展 `download_remote_images`(含文档内 URL 改写)。默认策略不变:远程图片保留 URL、下载为显式选项(需求 11.2)。

**Tech Stack:** 新增 trafilatura、beautifulsoup4;其余沿用。

**Spec:** `需求.txt` 四.3/十一/16.3/9.1(三 provider)/二(禁浏览器自动化)。

## Global Constraints

- **SSRF 防护**(四.3):仅 http/https;拒绝 localhost/127.0.0.0-8/0.0.0.0/10.0.0.0-8/172.16.0.0-12/192.168.0.0-16/169.254.0.0-16/::1/私有与链路本地 IP;域名解析后逐 IP 校验;重定向每一跳重新校验。
- 超时 30s、单响应最大 5MB(流式截断即断)、重定向≤5、图片单张≤5MB、单篇图片≤30 张。
- 提取失败**提示导入 HTML/Markdown**,不抛栈。
- 图片下载失败:保留原 URL + 记录 warning,不静默删除(11.3)。
- ZIP 仅在完整性校验通过后打包(16.3)。
- DeepSeek/GLM Provider 必须是**独立类**(需求 22 交付物),默认配置内置,行为与 OpenAI Provider 一致。
- 全部 TDD;外部 HTTP 一律 respx/假文件,不真联网。

## Review Focus

1. **SSRF 变体绕过**:十进制 IP(2130706433)、0x7f.1、域名解析到内网 → 守卫必须先解析再逐 IP 校验(T2 钉死)。
2. **改写漏改**:inline 图片(段落内)也要改写;原文引用与译文同时改(T3)。
3. **ZIP 掩盖破损**:integrity failed 时 export_zip 拒绝并返回 None(T5)。
4. **HTML 导入保真**:本地 HTML 的 pre/code/表格不丢(T4 验标题/段落/链接存在,弱断言保稳)。
5. **Provider 配置错位**:GLM base_url 与 DeepSeek 不同,测试断言各自请求打到各自 host(T1)。

---

# 任务分解

### T1: DeepSeek + GLM Provider
**Files:** `providers/deepseek_provider.py`、`providers/glm_provider.py`;Modify `main.py`(choices+工厂)、`ui/pages/new_translation_page.py`(下拉+工厂表);Test `tests/unit/providers/test_deepseek_glm.py`
**Interfaces:**
- `class DeepSeekProvider(OpenAIProvider):` `DEFAULTS = {"api_base": "https://api.deepseek.com", "model": "deepseek-chat"}`;`__init__(config=None)` 时用 `ProviderConfig.from_env("deepseek")` 并应用 DEFAULTS 缺省。
- `class GLMProvider(OpenAIProvider):` `DEFAULTS = {"api_base": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-flash"}`;同上。
- 工厂统一:`providers/factory.py: build_provider(name: str) -> BaseLLMProvider`(mock/openai/deepseek/glm;Key 取 secrets.get_api_key)。
- [ ] RED:两类 Provider 默认 base_url/model 正确;respx 断言 deepseek 请求打到 api.deepseek.com、glm 打到 open.bigmodel.cn;factory 四名字可用、缺 Key 报清晰错误。GREEN → commit `feat: deepseek and glm providers`。

### T2: NetGuard + URL 提取器
**Files:** `resources/net_guard.py`、`parsers/webpage_extractor.py`;Test `tests/unit/parsers/test_webpage_extractor.py`、`tests/unit/resources/test_net_guard.py`
**Interfaces:**
- `class NetGuard:` `validate_url(url) -> str`(仅 http/https、host 非空);`async def checked_get(url, *, timeout=30, max_bytes=5MB, max_redirects=5) -> httpx.Response`(循环手动 follow redirect,每跳重校验;流式读取超限即断,抛 `NetGuardError`);`is_private_ip(ip) -> bool`;DNS 解析缓存每请求即时。
- `class WebpageExtractor:` `async def fetch_article(url) -> FetchedArticle`;`@dataclass FetchedArticle: url, title, markdown, author="", published=""`;trafilatura.bare_extraction(html, output_format="markdown") 路线,失败回退正文缺失→抛 `ExtractionError`(消息含"请导入 HTML/Markdown");标题缺失取 URL 尾段。
- [ ] RED:respx 假站点返回带 h1/p/a/img 的 HTML → markdown 含标题段落;SSRF 清单逐项拒绝(127.0.0.1/10.1.2.3/192.168.1.1/169.254.1.1/0.0.0.0/::1/2130706433 数字 IP/解析到私网域名[respx 不拦 DNS → 单测 is_private_ip + validate 用 monkeypatch socket.getaddrinfo]);>5MB 截断抛错;redirect 6 跳抛错;非 200 抛错。GREEN → commit `feat: net guard and webpage extractor`。

### T3: 远程图片下载与引用改写
**Files:** Modify `resources/image_manager.py`;Test `tests/unit/resources/test_image_download.py`
**Interfaces:**
- `ImageManager.download_remote_images(doc: ParsedDocument, output_dir, *, limit=30, max_bytes=5MB) -> ImageDownloadResult(copied/failed/rewritten)`:收集全部 http(s) 图片引用(独立+inline,复用 collect 逻辑扩展);NetGuard 下载到 `output_dir/images/<sha8>.<ext>`(ext 取 URL 后缀白名单 png/jpg/jpeg/gif/svg/webp,默认 png);**改写** doc:对每个引用节点,raw 与 translated_content 中该 URL 替换为相对路径 `images/<file>`;失败→failed 列表保留原 URL。
- [ ] RED:respx 服务两张图 → 文件落盘+doc 内 URL(独立图与段落内联图)均改写;404 → 保留原 URL 且 failed 记录;data:/本地不动;超限拒下。GREEN → commit `feat: remote image download with reference rewrite`。

### T4: 本地 HTML 导入
**Files:** `parsers/html_parser.py`;Test `tests/unit/parsers/test_html_parser.py`
**Interfaces:** `html_to_markdown(html: str) -> str`:trafilatura 提取 markdown;空结果回退 BeautifulSoup:去 script/style/nav/footer/header/aside,h1-h6→#,p→段落,a→[text](href),img→![alt](src),pre→``` 围栏,li→-;两级都空→抛 `ParseError`。
- [ ] RED:含标题/段落/链接/代码/图片的 HTML → markdown 各元素在;script 内容不出现。GREEN → commit `feat: local html import`。

### T5: ZIP 导出
**Files:** `export/zip_exporter.py`;Test `tests/unit/export/test_zip_exporter.py`
**Interfaces:** `class ZipExporter:` `pack(export_result: ExportResult, zip_path=None) -> Path | None`(md_path 为 None → 拒绝返回 None;zip 打包 out_dir 全部文件;zip_path 缺省 out_dir/article.zip)。
- [ ] RED:四件套入包(integrity ok);md_path None → None 且不产 zip。GREEN → commit `feat: zip export`。

### T6: CLI/UI 接线 + Phase 5 验收
**Files:** Modify `main.py`(translate 支持 .html 输入、`--url`、`--images download|keep`、`--zip`;新增 `fetch URL [-o out.md]` 命令)、`ui/pages/new_translation_page.py`(URL 启用→开始时先抓取;图片处理下拉;provider 下拉含 GLM)、`ui/services/app_service.py`(fetch_url);Test `tests/acceptance/test_cli_phase5.py`
**Interfaces:** AppService:`async def fetch_url(url) -> FetchedArticle`;start_translation 不变;translate 主流程:input 为 .html → html_to_markdown;--url 优先于 input;--images download → 翻译后 ImageManager.download_remote_images(doc, out);--zip → ZipExporter.pack。
- [ ] RED→GREEN 场景:①translate .html 输入(mock)完成;②fetch 命令(respx)产出 markdown 文件;③--images download(respx 图)输出目录含 images/ 且 md 引用改写;④--zip 产 zip;⑤UI:URL 输入开始→先 fetch 再入翻译流程(FakeBridge/FakeService 断言调用序)。README 更新;`uv run pytest` 全绿;commit `feat: phase5 wiring url images html zip`。

## 完成标准
- 三 Provider 独立类 + factory;URL 提取带全套 SSRF/限制;图片下载改写;HTML 导入;ZIP;CLI/UI 可用;全量测试绿;live 不回归。

## Self-Review 记录
- 覆盖:四.3(T2/T6)、十一-11.2B/11.3(T3)、16.3(T5)、22-Provider 交付(T1)、HTML 导入(T4)、15.3 URL 与图片处理选项(T6)。
- 一致性:NetGuard 被 T2/T3 共享;FetchedArticle 由 T2 定义、T6 UI 消费;build_provider(name) 统一 CLI/UI 工厂(T1 定、T6 用)。
