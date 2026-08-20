"""部门/组织架构 CRUD + 服务层测试（Run65 Phase 9-5）。

覆盖：Department 模型 CRUD、树构建、SSO 同步、自动分配、统计。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base
from app.models.department import Department
from app.models.forms import Form, FormResponse


@pytest.fixture()
def db_session(tmp_path):
    """创建临时 SQLite 数据库 + Session。"""
    engine = create_engine(
        f"sqlite:///{tmp_path}/test_dept.db",
        connect_args={"check_same_thread": False},
    )
    from app import models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


# ── Department CRUD ──

def test_create_department(db_session: Session):
    """创建顶级部门。"""
    dept = Department(name="技术部", level=0, path="/技术部")
    db_session.add(dept)
    db_session.commit()
    db_session.refresh(dept)
    assert dept.id is not None
    assert dept.name == "技术部"
    assert dept.level == 0
    assert dept.path == "/技术部"


def test_create_child_department(db_session: Session):
    """创建子部门。"""
    parent = Department(name="技术部", level=0, path="/技术部")
    db_session.add(parent)
    db_session.commit()
    db_session.refresh(parent)

    child = Department(name="前端组", parent_id=parent.id, level=1, path="/技术部/前端组")
    db_session.add(child)
    db_session.commit()
    db_session.refresh(child)
    assert child.parent_id == parent.id
    assert child.level == 1
    assert child.path == "/技术部/前端组"


def test_delete_department_cascade(db_session: Session):
    """删除父部门应级联删除子部门。"""
    parent = Department(name="技术部", level=0, path="/技术部")
    db_session.add(parent)
    db_session.commit()
    db_session.refresh(parent)

    child = Department(name="前端组", parent_id=parent.id, level=1, path="/技术部/前端组")
    db_session.add(child)
    db_session.commit()

    db_session.delete(parent)
    db_session.commit()

    assert db_session.query(Department).count() == 0


# ── Service 层 ──

def test_get_department_tree(db_session: Session):
    """获取部门树（嵌套结构）。"""
    from app.services.department_service import create_department, get_department_tree

    tech = create_department(db_session, name="技术部")
    create_department(db_session, name="前端组", parent_id=tech.id)
    create_department(db_session, name="后端组", parent_id=tech.id)
    create_department(db_session, name="运营部")

    tree = get_department_tree(db_session)
    assert len(tree) == 2  # 技术部 + 运营部

    tech_node = next(n for n in tree if n["name"] == "技术部")
    assert len(tech_node["children"]) == 2


def test_sync_departments_from_sso(db_session: Session):
    """从 SSO 路径列表同步部门树。"""
    from app.services.department_service import sync_departments_from_sso

    paths = ["技术部/前端组", "技术部/后端组", "运营部"]
    count = sync_departments_from_sso(db_session, paths)
    assert count == 4  # 技术部 + 前端组 + 后端组 + 运营部

    tree_nodes = db_session.query(Department).all()
    assert len(tree_nodes) == 4


def test_assign_response_to_department(db_session: Session):
    """根据用户信息自动分配部门。"""
    from app.services.department_service import (
        assign_response_to_department,
        create_department,
    )

    tech = create_department(db_session, name="技术部")
    frontend = create_department(db_session, name="前端组", parent_id=tech.id)

    # 通过 department_id
    result = assign_response_to_department(db_session, None, {"department_id": frontend.id})
    assert result == frontend.id

    # 通过 department path（自动创建）
    result = assign_response_to_department(db_session, None, {"department": "运营部/客服组"})
    assert result is not None

    # 匿名用户
    result = assign_response_to_department(db_session, None, None)
    assert result is None


def test_get_department_stats(db_session: Session):
    """获取部门回复统计。"""
    from app.services.department_service import create_department, get_department_stats

    tech = create_department(db_session, name="技术部")
    form = Form(name="test", title="Test", definition={"fields": [], "layout": {}})
    db_session.add(form)
    db_session.commit()
    db_session.refresh(form)

    # 添加回复
    for _ in range(3):
        r = FormResponse(form_id=form.id, answers={}, department_id=tech.id)
        db_session.add(r)
    r = FormResponse(form_id=form.id, answers={}, department_id=None)
    db_session.add(r)
    db_session.commit()

    stats = get_department_stats(db_session, form.id)
    assert len(stats) == 2
    tech_stat = next(s for s in stats if s["department_name"] == "技术部")
    assert tech_stat["response_count"] == 3
