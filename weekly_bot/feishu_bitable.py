import json
from typing import Any

import lark_oapi as lark
from lark_oapi.api.bitable.v1 import (
    AppTableCreateHeader,
    AppTableField,
    AppTableFieldProperty,
    AppTableFieldPropertyOption,
    AppTableRecord,
    CreateAppTableFieldRequest,
    CreateAppTableRecordRequest,
    CreateAppTableRequest,
    CreateAppTableRequestBody,
    CreateAppTableResponse,
    GetAppTableRecordRequest,
    ListAppTableFieldRequest,
    ListAppTableRecordRequest,
    ListAppTableRequest,
    ReqTable,
    UpdateAppTableFieldRequest,
    UpdateAppTableRecordRequest,
)

from feishu_api.auth import get_bitable_access_token, get_tenant_access_token, get_user_access_token
from feishu_api.http_client import get_json
from weekly_bot.settings import FEISHU_BITABLE_WEB_BASE_URL


class FeishuBitableService:
    def __init__(self) -> None:
        self.client = (
            lark.Client.builder()
            .enable_set_token(True)
            .log_level(lark.LogLevel.INFO)
            .build()
        )
        self.http_token_type, self.http_token = get_bitable_access_token()
        try:
            self.bitable_option = (
                lark.RequestOption.builder()
                .user_access_token(get_user_access_token())
                .build()
            )
            self.bitable_token_type = "user"
        except Exception:
            self.bitable_option = (
                lark.RequestOption.builder()
                .tenant_access_token(get_tenant_access_token())
                .build()
            )
            self.bitable_token_type = "tenant"

    def _payload(self, response, action: str) -> dict[str, Any]:
        if not response.success():
            raise RuntimeError(
                f"{action}失败: code={response.code}, msg={response.msg}, "
                f"log_id={response.get_log_id()}, resp={response.raw.content}"
            )
        return json.loads(response.raw.content)

    def list_tables(self, app_token: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page_token = None
        while True:
            builder = ListAppTableRequest.builder().app_token(app_token).page_size(100)
            if page_token:
                builder = builder.page_token(page_token)
            response = self.client.bitable.v1.app_table.list(builder.build(), self.bitable_option)
            payload = self._payload(response, "获取数据表列表")
            data = payload.get("data", {})
            items.extend(data.get("items", []))
            if not data.get("has_more"):
                return items
            page_token = data.get("page_token")

    def list_fields(self, app_token: str, table_id: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page_token = None
        while True:
            builder = (
                ListAppTableFieldRequest.builder()
                .app_token(app_token)
                .table_id(table_id)
                .page_size(100)
            )
            if page_token:
                builder = builder.page_token(page_token)
            response = self.client.bitable.v1.app_table_field.list(builder.build(), self.bitable_option)
            payload = self._payload(response, "获取字段列表")
            data = payload.get("data", {})
            items.extend(data.get("items", []))
            if not data.get("has_more"):
                return items
            page_token = data.get("page_token")

    def list_records(self, app_token: str, table_id: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page_token = None
        while True:
            builder = (
                ListAppTableRecordRequest.builder()
                .app_token(app_token)
                .table_id(table_id)
                .page_size(500)
            )
            if page_token:
                builder = builder.page_token(page_token)
            response = self.client.bitable.v1.app_table_record.list(builder.build(), self.bitable_option)
            payload = self._payload(response, "获取记录列表")
            data = payload.get("data", {})
            items.extend(data.get("items", []))
            if not data.get("has_more"):
                return items
            page_token = data.get("page_token")

    def list_views(self, app_token: str, table_id: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page_token = None
        while True:
            query = {"page_size": 500}
            if page_token:
                query["page_token"] = page_token
            payload = get_json(
                f"/bitable/v1/apps/{app_token}/tables/{table_id}/views",
                self.http_token,
                query,
            )
            if payload.get("code") not in (None, 0):
                raise RuntimeError(f"获取视图列表失败: {payload}")
            data = payload.get("data", {})
            items.extend(data.get("items", []))
            if not data.get("has_more"):
                return items
            page_token = data.get("page_token")

    def create_record(self, app_token: str, table_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        request = (
            CreateAppTableRecordRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .request_body(AppTableRecord.builder().fields(fields).build())
            .build()
        )
        response = self.client.bitable.v1.app_table_record.create(request, self.bitable_option)
        return self._payload(response, "创建记录")

    def update_record(self, app_token: str, table_id: str, record_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        request = (
            UpdateAppTableRecordRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .record_id(record_id)
            .request_body(AppTableRecord.builder().fields(fields).build())
            .build()
        )
        response = self.client.bitable.v1.app_table_record.update(request, self.bitable_option)
        return self._payload(response, "更新记录")

    def get_record(self, app_token: str, table_id: str, record_id: str) -> dict[str, Any]:
        request = (
            GetAppTableRecordRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .record_id(record_id)
            .build()
        )
        response = self.client.bitable.v1.app_table_record.get(request, self.bitable_option)
        return self._payload(response, "获取记录详情")

    def create_table_from_template(
        self,
        *,
        app_token: str,
        template_table_id: str,
        table_name: str,
    ) -> dict[str, Any]:
        template_fields = self.list_fields(app_token, template_table_id)
        headers = []
        for field in template_fields:
            headers.append(
                AppTableCreateHeader(
                    {
                        "field_name": field["field_name"],
                        "type": field["type"],
                        "ui_type": field.get("ui_type"),
                        "property": field.get("property"),
                        "description": field.get("description"),
                    }
                )
            )

        body = CreateAppTableRequestBody.builder().table(
            ReqTable.builder().name(table_name).default_view_name("表格").fields(headers).build()
        ).build()
        request = CreateAppTableRequest.builder().app_token(app_token).request_body(body).build()
        response: CreateAppTableResponse = self.client.bitable.v1.app_table.create(request, self.bitable_option)
        return self._payload(response, "创建评分表")

    def ensure_single_select_option(
        self,
        *,
        app_token: str,
        table_id: str,
        field_name: str,
        option_name: str,
    ) -> None:
        fields = self.list_fields(app_token, table_id)
        target = next((field for field in fields if field.get("field_name") == field_name), None)
        if not target:
            raise RuntimeError(f"未找到字段 {field_name}")

        prop = target.get("property") or {}
        options = list(prop.get("options") or [])
        existing_names = {item.get("name") for item in options}
        if option_name in existing_names:
            return

        color = options[-1].get("color", 0) if options else 0
        option_models = [
            AppTableFieldPropertyOption.builder()
            .name(item.get("name"))
            .id(item.get("id"))
            .color(item.get("color", 0))
            .build()
            for item in options
            if item.get("name")
        ]
        option_models.append(
            AppTableFieldPropertyOption.builder()
            .name(option_name)
            .color(color)
            .build()
        )

        property_model = AppTableFieldProperty.builder().options(option_models).build()
        field_model = (
            AppTableField.builder()
            .field_name(target["field_name"])
            .type(target["type"])
            .ui_type(target.get("ui_type"))
            .property(property_model)
            .build()
        )

        request = (
            UpdateAppTableFieldRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .field_id(target["field_id"])
            .request_body(field_model)
            .build()
        )
        response = self.client.bitable.v1.app_table_field.update(request, self.bitable_option)
        self._payload(response, f"更新字段 {field_name} 选项")

    def ensure_text_field(self, *, app_token: str, table_id: str, field_name: str) -> None:
        fields = self.list_fields(app_token, table_id)
        if any(field.get("field_name") == field_name for field in fields):
            return

        request = (
            CreateAppTableFieldRequest.builder()
            .app_token(app_token)
            .table_id(table_id)
            .request_body(AppTableField.builder().field_name(field_name).type(1).build())
            .build()
        )
        response = self.client.bitable.v1.app_table_field.create(request, self.bitable_option)
        self._payload(response, f"创建字段 {field_name}")
    def build_table_url(self, app_token: str, table_id: str, view_id: str | None = None) -> str:
        url = f"{FEISHU_BITABLE_WEB_BASE_URL}/base/{app_token}?table={table_id}"
        if view_id:
            url += f"&view={view_id}"
        return url

    def get_table_url(self, app_token: str, table_id: str) -> str:
        try:
            views = self.list_views(app_token, table_id)
        except Exception:
            views = []

        view_id = ""
        for item in views:
            current = str(item.get("view_id") or item.get("id") or "").strip()
            if current:
                view_id = current
                break
        return self.build_table_url(app_token, table_id, view_id or None)
