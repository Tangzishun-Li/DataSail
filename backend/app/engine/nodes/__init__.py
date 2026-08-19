'''节点执行器包（由 nodes.py 拆分，A6 结构优化）。

公共 API 与拆分前等价：`from app.engine.nodes import execute_*` 全部可用。
- common.py     : 共享工具（协议 + 表达式/SQL/文本模板求值 + 单元格/参数转换）
- sources.py    : 数据源节点（start/sql/http/csv/excel/constant）
- transforms.py : transform 节点（map/filter/aggregate/dedup/compute/sort/limit）
- joins.py      : join 节点（hash join + 重名规避）
- outputs.py    : branch/output/union 节点
- scripts.py    : script 节点（Run40-A 受限 Python 代码沙箱 + 旧版表达式兼容）
'''
from .common import (
    ConnectionProvider, FileProvider, render_sql_final, render_sql_template,
    render_text_template, resolve_value, safe_eval,
)
from .charts import execute_chart
from .joins import execute_join
from .notify_node import CHANNEL_LABELS, execute_notify
from .outputs import apply_mask, execute_branch, execute_output, execute_union
from .scripts import execute_script
from .sources import (
    EXCEL_EXTENSIONS, execute_constant, execute_csv_source, execute_excel_source,
    execute_form_source, execute_http_source, execute_sql_source,
    execute_sql_source_mock, execute_start,
    parse_excel_bytes, parse_select_columns,
)
from .transforms import execute_transform
from .validate_window import execute_validate, execute_window

__all__ = [
    'ConnectionProvider', 'FileProvider',
    'EXCEL_EXTENSIONS', 'parse_excel_bytes', 'render_sql_final',
    'render_sql_template',
    'render_text_template', 'resolve_value', 'safe_eval',
    'apply_mask',
    'execute_branch', 'execute_chart', 'execute_constant', 'execute_csv_source',
    'execute_excel_source', 'execute_form_source', 'execute_http_source', 'execute_join',
    'execute_output', 'execute_script', 'execute_sql_source',
    'execute_sql_source_mock', 'execute_start', 'execute_transform',
    'execute_union', 'execute_validate', 'execute_window', 'parse_select_columns',
    'execute_notify', 'CHANNEL_LABELS',
]
