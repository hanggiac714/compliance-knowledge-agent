# 规知图谱｜企业制度问答与知识治理 Agent

基于 **LangGraph、Neo4j、PostgreSQL 与 FastAPI** 的个人 AI 应用项目。围绕采购、合同、付款等制度场景，贯通文件解析、结构化抽取、人工审核、双人确认发布和带原文证据的制度问答。

业务演示和评测使用开发者编写的合成制度资料。项目在本地验证，未作为真实企业生产系统上线。

## 解决的问题

- 制度分散且有版本、生效日期和金额边界，员工难以确认当前条件下的审批要求。
- 只检索到相似文本，不能保证结论满足权限、部门、岗位和例外条件。
- 制度更新需要审核依据和发布记录；跨存储同步失败后仍需知道什么可以用于回答。

## 核心功能

| 能力 | 实现 |
| --- | --- |
| 制度建模与取证 | 制度版本、条款、审批顺序、材料、适用范围和依赖关系；原文哈希及位置追溯 |
| 受限 Agent | 模型选择允许的事项与操作；服务端执行参数化只读 Cypher，复核证据，必要时澄清或转人工 |
| 文件导入与审核 | TXT、Markdown、文本型 PDF、DOCX；原件归档、结构化候选、审核修改留痕 |
| 变更治理 | 依赖反向影响分析、适用范围求交与结构化冲突候选，最终由人工复核 |
| 受控发布 | 审核包绑定来源和目录快照，内容审核与发布确认分离，两名管理员独立确认 |
| 一致性与恢复 | PostgreSQL 正式快照与 outbox；Neo4j 单调版本投影、幂等恢复、对账和重建 |
| 运行治理 | 持久任务租约、心跳、有限重试、预算、共享熔断与跨进程关联追踪 |

## 系统架构

![系统架构](docs/assets/architecture.png)

[查看矢量图](docs/assets/architecture.svg) · [架构与取舍](docs/design.md) · [运行说明](docs/getting-started.md) · [验证及限制](docs/validation.md)

当前完整架构以 PostgreSQL 保存正式知识事实，Neo4j 是可重建投影。模型负责受限规划及抽取候选；制度事实、权限与生效条件由服务端校验。问答不执行模型自由生成的 Cypher。

Streamlit 工作台直接复用服务层；FastAPI 同时提供 HTTP 接口。架构图中的调用路径为系统逻辑分层，不表示所有页面操作都经过 HTTP。

## 界面预览

以下是本地合成场景运行截图。问答和审核包截图来自历史验证，知识同步截图来自受管投影版本；截图中的修订号是拍摄时状态。

<details open>
<summary>制度问答与条款依据</summary>

![问答](docs/assets/qa.png)

</details>

<details>
<summary>发布前审核包</summary>

![审核包](docs/assets/review-package.png)

</details>

<details>
<summary>正式知识版本与图谱同步</summary>

![知识同步](docs/assets/knowledge-sync.png)

</details>

## 快速体验

Python 3.11+。下面的确定性预览不需要模型密钥或数据库，使用本地 JSON 实现同一图查询接口；它只用于体验基础问答，不代表已启用完整 PostgreSQL / Neo4j 发布链。

```bash
git clone https://github.com/hanggiac714/compliance-knowledge-agent.git
cd compliance-knowledge-agent
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS / Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/validate_dataset.py
python scripts/qa_demo.py
```

网页入口：`python -m streamlit run app.py`。HTTP 入口：`python -m uvicorn compliance_agent.api:app --app-dir src --host 127.0.0.1 --port 8000`，随后访问 `http://127.0.0.1:8000/docs`。

新克隆目录没有 `.env` 时默认使用本地数据和确定性规划；已有环境变量或自行创建的 `.env` 可能改变此行为。模型配置、隔离测试和完整组件的启用步骤见[运行说明](docs/getting-started.md)。

## 核心代码导航

| 入口 | 作用 |
| --- | --- |
| [langgraph_flow.py](src/compliance_agent/langgraph_flow.py) | route、query、verify、clarify、handoff、finish 状态编排 |
| [model_planner.py](src/compliance_agent/model_planner.py) / [qa_engine.py](src/compliance_agent/qa_engine.py) | 受限规划、事项校验、业务条件及证据组织 |
| [query_templates.py](src/compliance_agent/query_templates.py) / [neo4j_adapter.py](src/compliance_agent/neo4j_adapter.py) | 固定只读模板与图查询适配 |
| [contracts.py](src/compliance_agent/contracts.py) / [neo4j_importer.py](src/compliance_agent/neo4j_importer.py) | 数据契约、图谱建模与原子导入 |
| [document_intake.py](src/compliance_agent/document_intake.py) / [ingestion.py](src/compliance_agent/ingestion.py) | 文件解析与持久抽取任务 |
| [governance.py](src/compliance_agent/governance.py) | 依赖影响及结构化冲突候选 |
| [publication_workflow.py](src/compliance_agent/publication_workflow.py) | 职责分离、双人确认及发布恢复 |
| [knowledge_store.py](src/compliance_agent/knowledge_store.py) / [knowledge_projection.py](src/compliance_agent/knowledge_projection.py) | 正式事实、outbox 与 Neo4j 投影 |
| [projection_guard.py](src/compliance_agent/projection_guard.py) | 版本摘要和图谱证据一致性校验 |
| [model_client.py](src/compliance_agent/model_client.py) / [observability.py](src/compliance_agent/observability.py) | 模型调用治理及关联追踪 |
| [tests/](tests/) | 问答、权限、发布、任务和恢复测试 |

## 技术栈与验证边界

Python · FastAPI · Streamlit · LangGraph · Pydantic · Neo4j / Cypher · PostgreSQL / psycopg · SQLite（轻量体验及迁移来源）· Docker Compose · pytest。BGE / ONNX 语义匹配为可选组件。

历史受管版本在 80 条已知开发任务中通过 78 条，保留 2 项澄清/拒答差异；该结果不是生产准确率或新盲测。本仓库另行记录公开副本的实际测试结果，见[验证说明](docs/validation.md)。

- 抽取引用存在不等于语义正确；冲突候选不等于法律裁决。
- 两个数据库之间没有跨库 ACID；问答会校验正式快照与投影一致性。
- 未提供企业 SSO、生产 SLA 或独立业务标注；扫描页 OCR 与复杂版式不在已验证能力内。
- 模型凭证、数据库、上传文件、运行日志及私有学习笔记不随仓库发布。
- 本仓库未授予开源使用许可证，第三方组件按各自许可证使用；公开源码用于项目展示与阅读。
