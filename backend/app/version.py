"""版本信息：打镜像时由 deploy/scripts/upgrade.sh 从 git 读出，经 --build-arg 写成环境变量。
本地开发（不在镜像里）没有这些变量时显示 dev。"""
import os

VERSION = os.environ.get("NG_APP_VERSION") or "dev"      # git describe，如 v1.0.0-3-g3f47364
GIT_SHA = os.environ.get("NG_GIT_SHA") or ""             # 短提交号
BUILD_AT = os.environ.get("NG_BUILD_AT") or ""           # 打镜像时间（UTC）
