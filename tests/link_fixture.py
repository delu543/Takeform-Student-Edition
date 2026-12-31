"""Temporary links for redirection tests on systems that grant link creation."""

import unittest


def link(path, target, *, directory=False):
    try:
        path.symlink_to(target, target_is_directory=directory)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        raise unittest.SkipTest("此 Windows 账户无创建测试符号链接的权限") from exc
