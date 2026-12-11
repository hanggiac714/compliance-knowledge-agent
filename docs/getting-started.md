# 运行与验证

## 轻量预览（推荐首次阅读使用）

按 README 创建虚拟环境并安装 requirements.txt。新克隆目录不带 .env，默认 local 图实现、SQLite 与确定性规划，不需要 Neo4j、PostgreSQL 或模型 API。不要从其他项目复制 .env 或运行数据库。

```bash
python scripts/validate_dataset.py
python scripts/qa_demo.py
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m streamlit run app.py
```

HTTP 接口可独立启动：

```bash
python -m uvicorn compliance_agent.api:app --app-dir src --host 127.0.0.1 --port 8000
```

无凭证时只访问普通员工可见制度；会话和管理操作需要本地身份。`python scripts/init_identities.py` 生成本地凭证和哈希身份表，不会在终端输出凭证。凭证保存在 .access-tokens.local.json，需在自己本机读取后输入工作台，不要提交或截图分享。

## 可选真实模型

复制 .env.example 为 .env，仅在自己本机填写 COMPLIANCE_LLM_BASE_URL、COMPLIANCE_LLM_API_KEY、COMPLIANCE_LLM_MODEL。BASE_URL 为兼容 Chat Completions 的基础地址，代码追加 /chat/completions。

轻量预览应将 COMPLIANCE_GRAPH_BACKEND 改为 local、COMPLIANCE_SEMANTIC_BACKEND 保持 off。COMPLIANCE_PLANNER_MODE=model 启用真实模型；lexical 为确定性规划；auto 仅在模型三项配置完整时使用模型。真实模型调用可能产生供应商费用。

可选 BGE 依赖见 requirements-semantic.txt 和 scripts/download_semantic_model.py；默认不下载模型。

## Neo4j 单独体验

在 .env 设置自选 NEO4J_PASSWORD。使用 docker-compose.neo4j.yml 启动独立图数据库（7475 / 7688），再执行 scripts/neo4j_import.py。把 COMPLIANCE_GRAPH_BACKEND 设为 neo4j 后可体验图谱查询；这仍是 legacy 导入路径，不等于完整 managed 架构。

## 完整组件与发布协议

compose.clean.yml、compose.plan2.yml、compose.postgres.yml、compose.knowledge.yml 及 compose.release.yml 保留完整部署定义。它们依赖初始化后的身份、PostgreSQL 密码文件、schema、正式快照与受管选择标记，不能在空目录简单叠加后宣称初始化完成。历史本地镜像标签不会随源码上传。

`scripts/career_release_ci.py --isolated-only` 提供隔离组件验证入口，使用已知固定模型响应，并要求 Docker Compose、Linux 容器构建及 requirements-linux.lock.txt。它会创建隔离测试资源和本地密码文件；不需要真实主模型配置。具体流程可阅读脚本和 compose.capacity.yml。当前公开副本实际执行了哪些检查见 validation.md；未执行的完整容器链不标为通过。

requirements.txt 用于源码体验；requirements-linux.lock.txt 是历史 Python 3.11 Linux 容器的精确依赖记录，不保证适用于任意系统。原完整部署的本地数据、凭证和模型权重不分发。

## 配置与数据保护

开发模式只绑定本机回环地址。不要公开 .env、访问凭证、数据库文件、上传原件、模型权重和运行日志。不要对现有项目运行卷执行删除或初始化命令来尝试本仓库。
