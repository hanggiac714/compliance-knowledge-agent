# 架构与设计取舍

## 三条业务链

1. 文件归档 → 规范化 → 持久解析/抽取任务 → 引用候选 → 内容人工审核。
2. 影响/冲突复核 → 审核包绑定目录 → 两名管理员独立确认 → PostgreSQL 正式事实与 outbox → Neo4j 投影。
3. 问题及业务条件 → 受限规划 → 参数化只读查询 → 日期/角色/金额/范围检查 → 证据复核 → 回答、澄清或人工接管。

## 为什么使用图谱

制度问答不只是相似片段检索。版本、生效区间、审批顺序、条款依赖与反向影响需要明确关系。图谱承载这些结构；金额、部门岗位、例外等业务规则仍由服务端处理。可选语义匹配用于事项识别，不替代权限和证据校验。

## 节点与关系

14 类业务节点：Policy、PolicyVersion、Clause、SourceDocument、BusinessMatter、Role、Material、ProcessStep、Risk、ExceptionRule、Precondition、Department、BusinessRole、ExceptionDecision。

15 类关系：HAS_VERSION、HAS_CLAUSE、SUPPORTED_BY、APPLIES_TO、REQUIRES_APPROVAL_BY、REQUIRES_MATERIAL、TRIGGERS_RISK、HAS_EXCEPTION、REQUIRES_PRECONDITION、APPLICABLE_IN、APPLICABLE_FOR、HAS_STEP、OWNED_BY、HAS_EXCEPTION_DECISION、DEPENDS_ON。

Clause.data_json 保留完整条款契约；关系支持路径查询，position 保留列表顺序，ProcessStep.order 表达审批顺序。PolicyVersion.status 和生效区间共同约束历史日期查询。

## 正式事实与图谱投影

PostgreSQL 在一个事务中登记正式知识快照、发布回执、版本指针和 outbox。后台工作者领取快照后，在一个 Neo4j 事务中更新业务节点、Clause.projection_revision 和 ComplianceProjection 的 revision/digest。失败可以重试；旧任务不能降低图谱版本。

ComplianceWriteLock 协调项目内图谱写入。CompliancePublication 和 CompliancePublicationRevocation 保留旧图事务发布回执/撤销协议；当前 managed 模式正式回执位于关系库。四类控制节点没有连接到业务节点的关系边，而由程序通过身份、版本和摘要核验。

问答通过 ProjectionGuard 对照正式快照与图谱内容。投影待同步、摘要不符或请求期间版本改变时，拒绝使用旧依据。此机制不声称跨库分布式事务。

## Agent 边界

LangGraph 的实际节点为 route/query/verify/clarify/handoff/finish。模型从可见事项与有限操作中生成计划；服务端验证计划，并使用固定 Cypher 模板。证据必须可回到版本、条款和来源。返回人工接管标记不表示已连接企业人工工单系统。

## 发布与任务恢复

内容审核者不得确认自己的审核包；两名不同管理员确认后才可继续发布。审核包绑定快照和摘要，变更后需要重新核对。持久回执处理提交成功但确认丢失；任务租约、心跳、取消和提交围栏控制过期工作者。

## 当前边界

合成资料、本地身份、单 API 准入槽、小规模完整快照投影。正式快照最多 500 条条款；更大规模增量投影和集群全局限流未验证。模型服务未验证双供应商故障切换。
