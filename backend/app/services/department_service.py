"""部门服务层（Run65 Phase 9-5）。

提供部门 CRUD、树构建、SSO 同步、自动分配部门等功能。
"""
from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models.department import Department


def get_department_tree(db: Session) -> list[dict]:
    """返回完整部门树（嵌套 children 结构）。"""
    departments = db.query(Department).order_by(Department.path).all()
    dept_map: dict[int, dict] = {}
    roots: list[dict] = []

    for d in departments:
        node = {
            "id": d.id,
            "name": d.name,
            "parent_id": d.parent_id,
            "level": d.level,
            "path": d.path,
            "sso_external_id": d.sso_external_id,
            "children": [],
        }
        dept_map[d.id] = node

    for d in departments:
        node = dept_map[d.id]
        if d.parent_id and d.parent_id in dept_map:
            dept_map[d.parent_id]["children"].append(node)
        else:
            roots.append(node)

    return roots


def get_department_by_id(db: Session, dept_id: int) -> Department | None:
    """获取单个部门详情。"""
    return db.query(Department).filter(Department.id == dept_id).first()


def create_department(
    db: Session,
    name: str,
    parent_id: int | None = None,
    sso_external_id: str | None = None,
) -> Department:
    """创建部门。自动计算 level 和 path。"""
    level = 0
    path = f"/{name}"

    if parent_id is not None:
        parent = db.query(Department).filter(Department.id == parent_id).first()
        if parent:
            level = parent.level + 1
            path = f"{parent.path}/{name}"

    dept = Department(
        name=name,
        parent_id=parent_id,
        level=level,
        path=path,
        sso_external_id=sso_external_id,
    )
    db.add(dept)
    db.commit()
    db.refresh(dept)
    return dept


def update_department(
    db: Session, dept_id: int, name: str | None = None
) -> Department | None:
    """更新部门名称，同步更新 path。"""
    dept = db.query(Department).filter(Department.id == dept_id).first()
    if not dept:
        return None
    if name is not None:
        dept.name = name
        # 重建 path
        if dept.parent_id:
            parent = db.query(Department).filter(Department.id == dept.parent_id).first()
            dept.path = f"{parent.path}/{name}" if parent else f"/{name}"
        else:
            dept.path = f"/{name}"
    db.commit()
    db.refresh(dept)
    return dept


def delete_department(db: Session, dept_id: int) -> bool:
    """删除部门（级联删除子部门）。"""
    dept = db.query(Department).filter(Department.id == dept_id).first()
    if not dept:
        return False
    db.delete(dept)
    db.commit()
    return True


def sync_departments_from_sso(db: Session, department_paths: list[str]) -> int:
    """从 SSO userinfo 的 department 字段同步部门树。

    department_paths 示例: ['技术部/前端组', '技术部/后端组', '运营部']
    返回创建/更新的部门数量。
    """
    count = 0
    for dp in department_paths:
        parts = [p.strip() for p in dp.strip("/").split("/") if p.strip()]
        parent_id = None
        for i, part in enumerate(parts):
            existing = (
                db.query(Department)
                .filter(Department.name == part, Department.parent_id == parent_id)
                .first()
            )
            if existing:
                parent_id = existing.id
            else:
                dept = create_department(db, name=part, parent_id=parent_id)
                parent_id = dept.id
                count += 1
    return count


def assign_response_to_department(
    db: Session, response, user: dict | None
) -> int | None:
    """根据用户信息自动分配部门 ID。

    user 示例: {"department": "技术部/前端组"} 或 {"department_id": 3}
    返回 department_id（可为 None）。
    """
    if not user:
        return None

    # 优先使用 department_id
    dept_id = user.get("department_id")
    if dept_id:
        dept = db.query(Department).filter(Department.id == dept_id).first()
        if dept:
            return dept.id

    # 通过 department path 查找/创建
    dept_path = user.get("department")
    if dept_path:
        parts = [p.strip() for p in dept_path.strip("/").split("/") if p.strip()]
        parent_id = None
        for part in parts:
            existing = (
                db.query(Department)
                .filter(Department.name == part, Department.parent_id == parent_id)
                .first()
            )
            if existing:
                parent_id = existing.id
            else:
                dept = create_department(db, name=part, parent_id=parent_id)
                parent_id = dept.id
        return parent_id

    return None


def get_department_stats(db: Session, form_id: int) -> list[dict]:
    """获取各部门的回复统计。"""
    from ..models.forms import FormResponse

    rows = (
        db.query(
            FormResponse.department_id,
            func.count(FormResponse.id).label("response_count"),
        )
        .filter(FormResponse.form_id == form_id)
        .group_by(FormResponse.department_id)
        .all()
    )

    results = []
    for dept_id, count in rows:
        dept_name = "未分配"
        if dept_id:
            dept = db.query(Department).filter(Department.id == dept_id).first()
            dept_name = dept.name if dept else f"部门#{dept_id}"
        results.append({
            "department_id": dept_id,
            "department_name": dept_name,
            "response_count": count,
        })

    return sorted(results, key=lambda x: x["response_count"], reverse=True)
