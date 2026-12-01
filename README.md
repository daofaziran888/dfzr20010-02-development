# 体育赛事编排调度服务

赛程主管、裁判组和代表队通过调度服务管理比赛项目、场次编排、成绩录入和排名计算，确保每个赛项的赛程不冲突、成绩可溯源。

运行 `make setup` 安装依赖，`make run` 启动服务。OpenAPI 规范位于 `/openapi.json`，交互式接口文档位于 `/docs`。运行 `make test` 检查服务契约。

```sh
curl http://127.0.0.1:8000/api/health
curl -X POST http://127.0.0.1:8000/api/dispatch/jobs -H 'Content-Type: application/json' -d '{"reference":"RADIO-017","message":"发送排期"}'
curl -X POST http://127.0.0.1:8000/api/dispatch/claim -H 'Content-Type: application/json' -d '{"worker":"node-01"}'
curl http://127.0.0.1:8000/api/dispatch/jobs
```

用领取响应中的 `id` 与 `token` 向 `POST /api/dispatch/jobs/{id}/ack` 发送完成回执。租约有效期为 60 秒。重复投递相同编号及内容会返回原记录，编号冲突或租约失效返回 HTTP 409。数据保存在 `backend/runtime/`。`POST /api/intake/{模块}` 按各模块的字段契约登记资料。

颁奖批次与领证签收：`POST /api/intake/award_batch` 登记颁奖批次（批次名称、颁奖台、证书类型），动作 `核发批次` 后批次生效。证书记录登记到批次后，`GET /api/award_batch/{id}/view` 按批次核对哪些获奖者现在可以领证（领奖资格只来自已确认奖项和对应已确认选手）。证书确认印制后，动作 `领证签收`（`values` 带签收人、证书编号、颁奖台）对照核发批次核销，联单落下当时的颁奖批次和签收人，同一张证书只能核销一次。动作 `调整批次` 只改所属批次、实物保管台不动，未办完的签收可由保管台接续；动作 `交接实物` 把纸件移交新批次颁奖台后，新台才能核销该证。

```sh
curl http://127.0.0.1:8000/api/award_batch/1/view
curl -X POST http://127.0.0.1:8000/api/certificate/1/actions -H 'Content-Type: application/json' -d '{"action":"领证签收","values":{"签收人":"王飞人","证书编号":"C-18","颁奖台":"颁奖台M"}}'
```
