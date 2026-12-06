# pairwise-onboarding-permissions

## 领域

应用开发

## 主题

启动引导与权限申请

## 说明

返回按步骤栈、配色按主题、权限按场景。

## 目录

- `mobile/__init__.py`
- `mobile/onboard.py`：15 个待实现函数，当前全部抛出 `NotImplementedError`
- `tests/test_onboard.py`：15 个参数化用例
- `conftest.py`：把仓库根目录加入 `sys.path`

## 运行

```bash
python -m pytest -q
```

初始状态：15 个用例全部失败。
