# -*- coding: utf-8 -*-
"""
config_local_example.py —— API Key 配置示例

【使用步骤】
1. 把本文件复制一份，改名为 config_local.py
   （在资源管理器里右键 → 复制 → 粘贴 → 重命名）
2. 把下面的占位符替换成你的真实 API Key
3. 重启应用，首页顶部会显示"大模型 API 已配置"

【为什么要单独放一个文件？】
真实项目里 API Key 属于敏感信息，不能写进代码仓库，
否则一旦代码泄露，别人就能用你的 Key 消耗你的额度。
答辩时这一点可以作为"安全设计"的亮点说明。

【获取 Key 的步骤】
1. 打开 https://open.bigmodel.cn/usercenter/apikeys
2. 手机号注册并登录
3. 在 "API Keys" 页面点击创建，复制生成的 Key（以 sk- 开头）
"""

ZHIPU_API_KEY = "在这里粘贴你的Key"
