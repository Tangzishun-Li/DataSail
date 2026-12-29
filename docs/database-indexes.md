# 运行记录与定时任务索引升级

升级不重算历史结果，也不改动已有运行内容。部署前保留可恢复的数据库备份，大库安排低峰维护时间并预留索引和临时文件空间。

## 调度与历史记录

- 同一流程可以配置多个定时任务。任务详情按任务编号和流程编号查看历史。旧库中没有任务编号的运行、由上游带起的下游流程，仍可在全局运行历史中按流程查找。
- 同一触发时间由一个轮询进程认领。任务在队列中被暂停或修改后，旧的轮询结果失效。认领后先提交下次触发时间，再执行流程。遇到进程意外退出，本次触发不会自动重放，恢复后请先检查运行历史与外部写入结果，再决定是否手动运行。
- 同一个流程的不同触发时间、不同任务以及手动执行仍受原有流程互斥配置约束。API 和后台进程分开部署时，如需跨进程互斥，请在各进程设置 `DATASAIL_MULTI_INSTANCE_LOCK=true`。认领单个触发时间不能替代跨进程流程锁。
- 后台任务在节点之间和 SQL 分批读取时检查取消请求。跨进程读取取消标记的间隔约为一秒。等待外部请求返回或执行无检查点的操作时，需要等到下一个检查点才能停止。取消不会撤回已经完成的外部写入。

## SQLite

新库在建表时创建索引。旧库在启动时检查表、列和索引，缺少时补建运行状态、任务编号和调度到期时间三个索引。首次升级可能较慢，建索引期间其他连接的写入可能等待，建议先停止其他写入进程再启动新版。已有的 flow_id 索引可按同一流程的 rowid 逆序定位最近记录，保留原索引即可。参见 [SQLite 查询规划](https://www.sqlite.org/queryplanner.html) 和 [SQLite 连接隔离](https://www.sqlite.org/isolation.html)。

## PostgreSQL

新建运行表和调度表会自动包含下列索引。已有表的部署由维护人员按查询负载选用，应用启动时不会在大表上自动建索引。

| 索引 | 主要用途 |
| --- | --- |
| ix_flow_runs_status_created_id | 按运行状态和时间窗口定位失败记录，同一时刻按编号排序 |
| ix_flow_runs_flow_latest | 按流程编号查找最近一次运行和历史记录 |
| ix_flow_runs_schedule_id | 按任务编号查历史与成功率，多数已有部署已包含此索引 |
| ix_flow_schedules_enabled_next_id | 按启用状态、下次触发时间和编号查找到期任务 |

先确认连接的数据库和模式。下文按项目默认的 public 模式编写。建索引前后均可用下列查询核对现有定义与有效状态。已有等价索引时可跳过对应创建语句。

~~~sql
SELECT idx.relname, i.indisvalid, i.indisready, pg_get_indexdef(i.indexrelid)
FROM pg_index AS i
JOIN pg_class AS idx ON idx.oid = i.indexrelid
WHERE i.indrelid IN ('public.flow_runs'::regclass, 'public.flow_schedules'::regclass);
~~~

由单个维护会话在自动提交模式逐条运行，各条语句之间等待前一条完成。并发建索引会额外消耗磁盘和 CPU，可能等待较长的事务。不要把语句放入事务块或多个应用实例的启动脚本。

~~~sql
CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_flow_runs_status_created_id
    ON public.flow_runs (status, created_at, id);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_flow_runs_flow_latest
    ON public.flow_runs (flow_id, id);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_flow_runs_schedule_id
    ON public.flow_runs (schedule_id);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_flow_schedules_enabled_next_id
    ON public.flow_schedules (enabled, next_run_at, id);
~~~

同名索引会让创建语句跳过。核对列顺序及 indisvalid、indisready 均为 true 后再认定可用。若创建中断，先确认相关操作已结束，再由维护人员处理残留的无效索引并按需重建。参见 [PostgreSQL 并发创建索引](https://www.postgresql.org/docs/current/sql-createindex.html) 和 [pg_index 状态说明](https://www.postgresql.org/docs/current/catalog-pg-index.html)。

## 回退

回退应用版本可以保留新增的普通索引。若需释放空间，先核对索引创建前的清单，确认只移除本次新增的索引。SQLite 新版启动会再次补建上述缺失索引，因此需要先回退应用。不要移除原有主键、外键关联索引或其他业务索引。
