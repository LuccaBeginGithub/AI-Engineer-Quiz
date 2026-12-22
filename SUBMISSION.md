# Keepstack 素材检索与导出

## 运行与验证

在仓库根目录执行以下命令，用题目的标准 Seed 启动。已装好 `.venv` 时可以跳过前两行。

```bash
uv venv --python 3.12
uv pip install --python .venv/bin/python -e '.[dev]'
export KEEPSTACK_AI_ENABLED=false KEEPSTACK_OCR_ENABLED=false
export KEEPSTACK_HOST=127.0.0.1
export KEEPSTACK_DATA_DIR="$(mktemp -d)"
.venv/bin/python -m keepstack seed
.venv/bin/python -m keepstack
```

浏览器打开 http://localhost:8000，使用演示账号 `admin` / `admin`。
标准 Seed 实测生成 24 条素材和 3 个集合。

验证 Harbor 场景时，用下面的生成命令替换标准 Seed，并用同一个新目录启动服务。
场景会生成 22 条素材，包括时间相同的匹配项和关键词、集合、类型、标签、状态对照项。

```bash
export KEEPSTACK_DATA_DIR="$(mktemp -d)"
.venv/bin/python -m tests.search_demo
.venv/bin/python -m keepstack
```

在 Library 搜索 `harbor`，选择 **Harbor Campaign** 和 `image`，包含
`approved`、`campaign`，排除 `internal`、`restricted`。预期匹配 13 条，
第二页只有 1 条，从任一页导出都会得到同序的全部 13 条。

```bash
KEEPSTACK_AI_ENABLED=false KEEPSTACK_OCR_ENABLED=false .venv/bin/python -m pytest -q -rs
```

- Python 3.12 实测通过 38 项，跳过本地视觉模型与 Tesseract 相关的 2 项。
- Chromium 实测了第二页下载、两种时间顺序、集合卡片保留已有筛选、热门列表之外的完整标签、
  编辑后回到有效页和一键清除。用延迟响应和 HTTP 503 验证了旧请求失效、零匹配、列表重试和下载失败提示。

## 接口与取舍

- 列表和 CSV 沿用 Bearer 登录鉴权及相同的关键词匹配、筛选与顺序。多标签用可重复的
  `include_tag`、`exclude_tag` 参数，旧的 `tag` 也可作为一个包含条件。
  标签按完整名称匹配，SQL 使用绑定参数及 SQLite JSON 函数传入标签数组。
- Library 每页 12 条。API 接受 `limit` 1 至 200 和非负的 64 位整数 `offset`。
  创建时间相同时按同方向的素材 ID 排序。偏移分页和列表与导出一致性以数据不变为前提。
  清除筛选时保留当前排序。
- `GET /api/assets/export.csv` 返回 UTF-8 编码的 `keepstack-assets.csv`。
  `tags` 单元格内是按名称排序的 JSON 字符串数组，素材没有标签时为 `[]`。
  CSV 在请求内生成并暂存于内存，内存用量随导出大小增长。
- 标题、描述与标签的编辑和 FTS 更新在同一事务提交。Library 使用关键词搜索，既有语义接口仍可调用。

本题验收范围已完成。范围外的基线问题包括素材详情中的原文件下载链接依赖浏览器直接导航，
而文件接口要求 Bearer 请求头。语义相关性沿用原实现。
