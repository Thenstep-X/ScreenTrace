"""插件模板 —— 复制到 plugins/ 下即可生效，或直接在“插件工坊”里新建。

钩子一览（全部可选）：
  on_load(ctx)                 加载/热重载时
  on_unload(ctx)               卸载时
  on_tick(ctx)                 约每 15 秒
  on_session(ctx, session)     一段应用会话结束
  on_shot(ctx, shot)           截图分析完成
  on_digest(ctx, stats)        返回字符串会追加进每日思考
  widget(ctx)                  返回仪表盘卡片 {"title","html","js"}
  commands(ctx)                返回操作按钮 [{"id","label"}]
  run_command(ctx, command_id) 执行按钮

ctx 提供：log / notify / kv_get / kv_set / kv_all / today / day_stats / snapshot / setting，
以及 ctx.app（完整应用对象）。代码在本机进程内运行，没有权限拦截——请只运行自己信任的插件。
"""

PLUGIN = {
    "id": "my_plugin",
    "name": "我的插件",
    "version": "1.0",
    "author": "我",
    "description": "插件模板",
}


def on_load(ctx):
    ctx.log("插件已加载")


def on_tick(ctx):
    pass


def on_session(ctx, session):
    pass


def on_shot(ctx, shot):
    pass


def on_digest(ctx, stats):
    return None


def widget(ctx):
    return None


def commands(ctx):
    return [{"id": "hello", "label": "打个招呼"}]


def run_command(ctx, command_id):
    if command_id == "hello":
        ctx.notify(PLUGIN["name"], "你好，插件已经开始工作了。")
        return {"ok": True, "message": "已发送问候"}
    return {"ok": False, "message": "未知命令"}