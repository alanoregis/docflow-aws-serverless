import json
import os
import uuid
from datetime import datetime, timezone
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

BUCKET_NAME = os.environ["BUCKET_NAME"]
URL_EXPIRATION = int(os.environ.get("URL_EXPIRATION", "300"))
DYNAMODB_TABLE = os.environ.get("DYNAMODB_TABLE", "docflow-registro-acessos")

s3_client = boto3.client("s3", config=Config(signature_version="s3v4"))
dynamodb = boto3.resource("dynamodb")
tabela_acessos = dynamodb.Table(DYNAMODB_TABLE)


def limpar_user_id(user_id):
    """Sanitiza o ID do usuario para impedir Path Traversal."""
    if not user_id or ".." in user_id or "/" in user_id or "\\" in user_id:
        return ""
    return "".join(c for c in user_id if c.isalnum() or c in "-_")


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
    query = event.get("queryStringParameters") or {}
    user_id_bruto = query.get("user_id") or event.get("user_id", "")
    file_name = (query.get("file_name") or event.get("file_name", "")).strip()

    user_id = limpar_user_id(user_id_bruto.strip())
    if not user_id:
        return resposta(400, {"erro": "Informe um 'user_id' válido."})

    if "/" in file_name or "\\" in file_name or ".." in file_name:
        registrar_acesso(user_id, "TENTATIVA_INVALIDA", file_name, 400, "Path traversal bloqueado")
        return resposta(400, {"erro": "Nome de arquivo inválido."})

    if not file_name:
        prefixo = f"{user_id}/"
        resultado = s3_client.list_objects_v2(Bucket=BUCKET_NAME, Prefix=prefixo)
        arquivos = [
            {
                "arquivo": obj["Key"].replace(prefixo, "", 1),
                "tamanho_bytes": obj["Size"],
                "ultima_modificacao": obj["LastModified"].isoformat(),
            }
            for obj in resultado.get("Contents", [])
            if obj["Key"] != prefixo
        ]
        registrar_acesso(user_id, "LISTAGEM", "*", 200, f"{len(arquivos)} arquivo(s) listado(s)")
        return resposta(200, {"user_id": user_id, "arquivos": arquivos})

    s3_key = f"{user_id}/{file_name}"

    try:
        info = s3_client.head_object(Bucket=BUCKET_NAME, Key=s3_key)
        url_assinada = s3_client.generate_presigned_url(
            ClientMethod="get_object",
            Params={"Bucket": BUCKET_NAME, "Key": s3_key},
            ExpiresIn=URL_EXPIRATION,
        )

        registrar_acesso(user_id, "PRESIGNED_URL_GERADA", file_name, 200, f"Expira em {URL_EXPIRATION}s")

        return resposta(
            200,
            {
                "user_id": user_id,
                "arquivo": file_name,
                "caminho_s3": s3_key,
                "tamanho_bytes": info["ContentLength"],
                "tipo": info.get("ContentType"),
                "classe_armazenamento": info.get("StorageClass", "STANDARD"),
                "criptografia": info.get("ServerSideEncryption", "AES256"),
                "ultima_modificacao": info["LastModified"].isoformat(),
                "expira_em_segundos": URL_EXPIRATION,
                "url_assinada": url_assinada,
            },
        )

    except ClientError as e:
        codigo = e.response["Error"]["Code"]
        if codigo in ("404", "NoSuchKey"):
            registrar_acesso(user_id, "ACESSO_NEGADO_404", file_name, 404, "Arquivo não pertence ao prefixo")
            return resposta(
                404,
                {"erro": f"Arquivo '{file_name}' não encontrado para o usuário '{user_id}'."},
            )
        return resposta(500, {"erro": f"Erro ao consultar S3: {codigo}"})
