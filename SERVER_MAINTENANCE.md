# 服务器维护手册（Feishu Super Admin Bot）

适用项目路径：`/home/feishu-bot`

适用服务：`feishu-super-admin.service`

## 1. 快速检查

```bash
# 查看服务状态
sudo systemctl status feishu-super-admin.service --no-pager -l

# 查看5000端口监听
sudo lsof -i :5000 -nP
# 或
sudo ss -lntp | grep :5000
```

## 2. 重启服务

```bash
sudo systemctl daemon-reload
sudo systemctl restart feishu-super-admin.service
sudo systemctl status feishu-super-admin.service --no-pager -l
```

## 3. 查看服务配置文件

```bash
# 查看完整生效配置（推荐）
sudo systemctl cat feishu-super-admin.service

# 典型文件路径
sudo ls -l /etc/systemd/system/feishu-super-admin.service
```

当前已确认启动命令应为：

```bash
/home/feishu-bot/.venv/bin/python /home/feishu-bot/super_admin_bot.py --mode webhook
```

## 4. 实时日志与历史日志

```bash
# 实时追踪
sudo journalctl -u feishu-super-admin.service -f

# 最近200行
sudo journalctl -u feishu-super-admin.service -n 200 --no-pager

# 按时间查看
sudo journalctl -u feishu-super-admin.service --since "2026-04-21 00:00:00" --no-pager
```

## 5. 如果只知道端口，不知道服务名

```bash
# 先找到监听5000的进程
sudo lsof -i :5000 -nP

# 假设进程PID=3092594，查看启动命令/工作目录/父进程
ps -fp 3092594
sudo tr '\0' ' ' < /proc/3092594/cmdline ; echo
sudo readlink -f /proc/3092594/cwd
ps -o ppid= -p 3092594 | xargs -I{} ps -fp {}

# 通过 cgroup 反查 systemd 服务
cat /proc/3092594/cgroup
grep -oE '[^/]+\.service' /proc/3092594/cgroup
```

## 6. 开机自启与常用操作

```bash
# 开机自启
sudo systemctl enable feishu-super-admin.service

# 取消开机自启
sudo systemctl disable feishu-super-admin.service

# 停止/启动
sudo systemctl stop feishu-super-admin.service
sudo systemctl start feishu-super-admin.service
```

## 7. 服务文件模板（重建时参考）

文件：`/etc/systemd/system/feishu-super-admin.service`

```ini
[Unit]
Description=Feishu Super Admin Bot
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=/home/feishu-bot
ExecStart=/home/feishu-bot/.venv/bin/python /home/feishu-bot/super_admin_bot.py --mode webhook
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

应用配置：

```bash
sudo systemctl daemon-reload
sudo systemctl restart feishu-super-admin.service
sudo systemctl enable feishu-super-admin.service
```

## 8. 发布更新后的标准步骤

```bash
cd /home/feishu-bot
# 拉代码（如果使用git）
# git pull

# 如有依赖变化
/home/feishu-bot/.venv/bin/pip install -r requirements.txt

# 重启服务
sudo systemctl restart feishu-super-admin.service

# 看日志确认
sudo journalctl -u feishu-super-admin.service -n 100 --no-pager
```

## 9. 常见故障排查

1. 服务重启后立即退出
```bash
sudo systemctl status feishu-super-admin.service --no-pager -l
sudo journalctl -u feishu-super-admin.service -n 200 --no-pager
```
重点检查：`.env` 配置、Python 虚拟环境路径、脚本路径是否存在。

2. 端口5000未监听
```bash
sudo lsof -i :5000 -nP
sudo systemctl restart feishu-super-admin.service
```

3. 改了 service 文件不生效
```bash
sudo systemctl daemon-reload
sudo systemctl restart feishu-super-admin.service
```
