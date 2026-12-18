import base64
import json
import os
import uuid
from datetime import datetime, timezone
import boto3
from botocore.exceptions import ClientError

BUCKET_NAME = os.environ["BUCKET_NAME"]
DYNAMODB_TABLE = os.environ.get("DYNAMODB_TABLE", "docflow-registro-acessos")

s3_client = boto3.client("s3")
dynamodb = boto3.resource("dynamodb")
tabela_acessos = dynamodb.Table(DYNAMODB_TABLE)

EXTENSOES_PERMITIDAS = {".pdf", ".png", ".jpg", ".jpeg"}
TAMANHO_MAXIMO_BYTES = 5 * 1024 * 1024  # 5 MB


def limpar_user_id(user_id):
    """Sanitiza o ID do usuario para impedir Path Traversal."""
    if not user_id or ".." in user_id or "/" in user_id or "\\" in user_id:
        return ""
    return "".join(c for c in user_id if c.isalnum() or c in "-_")


def tipo_conteudo(extensao):
    mapa = {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }
    return mapa.get(extensao, "application/octet-stream")


def registrar_acesso(user_id, acao, arquivo, status_http, detalhe=""):
    """Registra trilha de auditoria no Amazon DynamoDB."""
    try:
        agora = datetime.now(timezone.utc).isoformat()
        tabela_acessos.put_item(
            Item={
                "user_id": user_id,
                "data_hora": f"{agora}#{uuid.uuid4().hex[:6]}",
                "acao": acao,
                "arquivo": arquivo,
                "status_http": status_http,
                "detalhe": detalhe,
            }
        )
    except Exception as e:
        print(f"Aviso: falha ao gravar auditoria no DynamoDB: {e}")


def resposta(status_code, corpo):
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
        },
        "body": json.dumps(corpo, ensure_ascii=False),
    }


def lambda_handler(event, context):
    try:
        if "body" in event and event["body"] is not None:
            raw_body = event["body"]
            if event.get("isBase64Encoded"):
                raw_body = base64.b64decode(raw_body).decode("utf-8")
            dados = json.loads(raw_body) if isinstance(raw_body, str) else raw_body
        else:
            dados = event
    except Exception:
        return resposta(400, {"erro": "JSON inválido no corpo da requisição."})

    user_id = limpar_user_id(str(dados.get("user_id", "")).strip())
    file_name = str(dados.get("file_name", "")).strip()
    file_content_b64 = str(dados.get("file_content", "")).strip()

    if not user_id:
        return resposta(400, {"erro": "Campo 'user_id' é obrigatório e válido."})
    if not file_name or "/" in file_name or "\\" in file_name or ".." in file_name:
        return resposta(400, {"erro": "Campo 'file_name' inválido."})
    if not file_content_b64:
        return resposta(400, {"erro": "Campo 'file_content' (em base64) é obrigatório."})

    extensao = os.path.splitext(file_name)[1].lower()
    if extensao not in EXTENSOES_PERMITIDAS:
        return resposta(
            400,
            {"erro": f"Formato '{extensao}' não permitido. Use: {', '.join(EXTENSOES_PERMITIDAS)}"},
        )

    try:
        arquivo_bytes = base64.b64decode(file_content_b64, validate=True)
    except Exception:
        return resposta(400, {"erro": "Conteúdo em 'file_content' não é um Base64 válido."})

    if len(arquivo_bytes) > TAMANHO_MAXIMO_BYTES:
        return resposta(400, {"erro": "Arquivo excede o limite de 5 MB."})

    s3_key = f"{user_id}/{file_name}"
    try:
        s3_client.put_object(
            Bucket=BUCKET_NAME,
            Key=s3_key,
            Body=arquivo_bytes,
            ContentType=tipo_conteudo(extensao),
            Metadata={"user-id": user_id},
        )

        registrar_acesso(user_id, "UPLOAD", file_name, 201, f"Salvo em {s3_key}")

        return resposta(
            201,
            {
                "mensagem": "Documento enviado com sucesso!",
                "user_id": user_id,
                "arquivo": file_name,
                "caminho_s3": s3_key,
                "tamanho_bytes": len(arquivo_bytes),
            },
        )
    except ClientError as e:
        codigo = e.response["Error"]["Code"]
        registrar_acesso(user_id, "UPLOAD_ERRO", file_name, 500, codigo)
        return resposta(500, {"erro": f"Erro ao salvar no S3: {codigo}"})
