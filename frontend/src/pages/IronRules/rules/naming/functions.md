---
id: functions
title: 函数与组件命名规范
category: naming
tags: [naming, 命名, 函数, 组件, api, 路由]
version: 1.0.0
updated: 2026-08-22
source: 李唐·网络运营部
---

## 动词表（统一语义，禁止自造同义词）

| 意图 | 用词 | 禁用 |
|------|------|------|
| 获取 | get / list / query | fetch*（前端 API 层除外）、load* |
| 创建 | create | add、new、insert |
| 更新 | update | modify、change、edit |
| 删除 | delete / remove | destroy、del |
| 校验 | validate（格式）/ verify（身份/签名）| check |
| 判空/存在 | exists / has_ | is_empty |

## Python

```python
def create_form(db: Session, payload: FormCreate) -> Form: ...   # 服务层：动词+名词
def list_responses(form_id: int, page: int = 1) -> list[FormResponse]: ...
def is_owner(user: User, resource: Owned) -> bool: ...           # 布尔谓词 is_/has_
```

## TypeScript / React

```tsx
// 组件：PascalCase；文件同名
export default function IronRulesPage() {}
// 事件处理 handleXxx，回调 prop onXxx
const handleSubmit = () => {}
<Dialog onClose={handleClose} />
// 自定义 hook：use 前缀
function useIronRules() { return { rules, loading } }
```

## 后端路由命名

- 路由函数 = HTTP动词 + 资源：`create_form` / `get_form` / `list_forms` / `delete_form`
- FastAPI router tag 与资源名一致：`router = APIRouter(prefix="/forms", tags=["forms"])`

## 数据库操作函数

DAO/服务层统一 `get_/list_/create_/update_/delete_` 前缀，一眼看出副作用。
