# DocFlow — Arquitetura Serverless de Gestão e Arquivamento de Documentos para IA

Projeto desenvolvido pela consultoria **Cloud One** para o case de arquitetura da startup **DocFlow** (Agente de IA para extração inteligente de dados em PDFs e imagens).

---

## 🎯 O Problema de Negócio

A **DocFlow** atua no modelo SaaS em fase de hipercrescimento recebendo cerca de **50 mil novos documentos por mês**. Para manter o modelo sustentável e seguro, a arquitetura precisava resolver quatro desafios simultâneos:

1. **Retenção permanente:** nenhum arquivo pode ser deletado, pois compõe o ativo intelectual histórico para treinamento de futuros modelos de IA.
2. **Acesso rápido no 1º ano vs. economia no longo prazo:** clientes precisam acessar documentos recentes imediatamente, mas manter tudo em armazenamento quente torna o negócio financeiramente inviável após 12 meses.
3. **Isolamento rigoroso entre clientes:** cada usuário só pode listar e visualizar seus próprios documentos, sem exposição pública do repositório.
4. **Escalabilidade e zero ociosidade:** suportar crescimento de volume sem gerenciar servidores dedicados 24/7.

---

## 🏗️ Arquitetura da Solução

![Diagrama de Arquitetura AWS - DocFlow](diagrams/docflow-arquitetura.png)

> O arquivo editável do diagrama está disponível em [diagrams/docflow-arquitetura-aws.drawio](diagrams/docflow-arquitetura-aws.drawio).

### Fluxo Ponta a Ponta

1. **Entrega Web & Borda:** O usuário acessa o portal web estático (`web/index.html`) entregue pelo **Amazon CloudFront** a partir de um **Amazon S3** privado via **OAC (Origin Access Control)**, protegido contra DDoS pelo **AWS Shield Standard**.
2. **Autenticação:** O cliente autentica no **Amazon Cognito** e recebe um **Token JWT**.
3. **Upload (`POST /documentos`):** O **Amazon API Gateway** valida o JWT e aciona a **AWS Lambda** (`Python 3.12 | arm64`), que sanitiza o `user_id`, valida extensão/tamanho do arquivo e grava no **Amazon S3** usando o prefixo do dono (`usuario-123/documento.pdf`).
4. **Consulta & Presigned URL (`GET /documentos`):** A Lambda de recuperação força o prefixo do solicitante, valida a existência do objeto e gera uma **Presigned URL temporária (300s)** para download direto via HTTPS, mantendo o bucket 100% fechado.
5. **Auditoria & Observabilidade:** Todas as ações (upload, listagem, geração de URL e tentativas `404` bloqueadas) são gravadas no **Amazon DynamoDB** (`docflow-registro-acessos`), enquanto logs, métricas (`Count`, `Latency`, `Errors`) e alarmes são acompanhados no **Amazon CloudWatch**.
6. **Ciclo de Vida (Lifecycle):** Após **365 dias**, o S3 transiciona os documentos automaticamente para o **S3 Glacier Deep Archive**, reduzindo o custo de armazenamento em ~95% sem deletar nenhum dado.

---

## 📂 Estrutura do Repositório

```text
docflow-aws-serverless/
├── diagrams/
│   ├── docflow-arquitetura-aws.drawio   # Diagrama editável (Draw.io)
│   └── docflow-arquitetura.png          # Diagrama exportado
├── iam/
│   ├── lambda-dynamodb-policy.json      # Permissão mínima de auditoria no DynamoDB
│   ├── lambda-s3-policy.json            # Permissão S3 sem s3:DeleteObject
│   └── s3-bucket-policy.json            # Bloqueio de conexões sem HTTPS
├── lambda/
│   ├── retrieve/lambda_function.py      # Listagem isolada, Presigned URL e auditoria
│   └── upload/lambda_function.py        # Validação, upload por prefixo e auditoria
├── web/
│   └── index.html                       # Portal SaaS (Cognito JWT + API Gateway)
├── .gitignore
└── README.md
```

---

## 🧠 Decisões Arquiteturais e Trade-offs

| Decisão | Alternativa Descartada | Justificativa |
|---|---|---|
| **API Gateway + AWS Lambda (`arm64`)** | EC2 + Load Balancer | Carga variável não justifica custo fixo 24/7; processadores Graviton (`arm64`) reduzem ~20% o custo de computação. |
| **S3 Standard → Glacier Deep Archive (365d)** | Manter tudo em S3 Standard / EFS | Redução de **US$ 0,023/GB** para **US$ 0,00099/GB/mês** (~95% de economia) preservando o histórico para treino futuro de IA. |
| **Sem Amazon Inspector** | Ativar Inspector | Arquitetura 100% serverless (sem instâncias EC2 ou SO para escanear). |
| **SSE-S3 + Throttling no MVP** | AWS KMS + AWS WAF pagos no MVP | Mantém custo base enxuto no MVP; **Route 53**, **WAF**, **KMS** e **Amazon Bedrock** (extração/geração de texto em PDFs) ficam mapeados na arquitetura como evolução de escala e IA. |

---

## 🔒 Camadas de Segurança

- **Identidade e Acesso:** Autenticação de usuários via **Amazon Cognito (JWT)**; equipe interna segregada em grupos nominais no **IAM** com MFA; Role das Lambdas aplicando **Least Privilege** sem permissão `s3:DeleteObject`.
- **Proteção de Rede e API:** **AWS Shield Standard** na borda, **HTTPS obrigatório** (Bucket Policy nega `aws:SecureTransport: false`), **CORS** e **Throttling** no API Gateway.
- **Isolamento de Dados:** **Block Public Access (4/4)** na conta e nos buckets, criptografia **SSE-S3 (AES-256)**, **Versionamento** ativo, sanitização contra *Path Traversal* (`../`), organização por prefixo (`{user_id}/`) e **Presigned URLs** com expiração de 300 segundos.
- **Auditoria:** Trilha completa de acessos e bloqueios `404` no **Amazon DynamoDB**.

---

## 💰 Estimativa de Custos (FinOps — AWS Pricing Calculator)

Simulação em `us-east-1` considerando **50 mil arquivos/mês** (média de ~500 KB = **25 GB/mês**) e **150 mil requisições/mês**, no cenário do **Ano 2** (**300 GB** no S3 Standard + **300 GB** arquivados no Glacier Deep Archive + 50k transições de lifecycle):

| Serviço | Custo Mensal Estimado |
|---|---|
| **Amazon S3** (Standard + Glacier Deep Archive + Transições) | US$ 10,02 |
| **AWS Lambda** (`arm64` — dentro do Free Tier) | US$ 0,00 |
| **Amazon API Gateway** (150k req/mês) | US$ 0,15 – US$ 0,53 |
| **CloudFront / Cognito / DynamoDB / Shield Standard** | US$ 0,00 *(Free Tier / padrão)* |
| **Total Estimado** | **~US$ 10,17 / mês (~US$ 122,04 / ano)** |

> *Nota:* A restauração padrão de objetos no Glacier Deep Archive leva até ~12 horas e possui taxa de transição de US$ 0,05 por 1.000 objetos — trade-off aceitável para dados históricos destinados a treinamento em lote de IA.

---

## 🚀 Como Reproduzir o Ambiente

1. **Amazon S3:** Crie o bucket de documentos com *Block Public Access (4/4)*, *Versionamento*, *SSE-S3*, regra de *Lifecycle* (365 dias → *Glacier Deep Archive*) e aplique `iam/s3-bucket-policy.json`.
2. **Amazon DynamoDB:** Crie a tabela `docflow-registro-acessos` (`user_id` Partition Key, `data_hora` Sort Key).
3. **AWS IAM:** Crie uma Role para Lambda anexando `AWSLambdaBasicExecutionRole`, `iam/lambda-s3-policy.json` e `iam/lambda-dynamodb-policy.json`.
4. **AWS Lambda:** Crie as duas funções (`Python 3.12`, `arm64`) usando os códigos em `lambda/upload/` e `lambda/retrieve/`, configurando as variáveis `BUCKET_NAME`, `DYNAMODB_TABLE` e `URL_EXPIRATION=300`.
5. **Amazon Cognito & API Gateway:** Crie um User Pool SPA no Cognito, configure um Autorizador Cognito no API Gateway (`/prod/documentos` para `POST` e `GET`, mantendo `OPTIONS` aberto para CORS).
6. **Frontend (S3 + CloudFront):** Substitua `CLIENT_ID` e `API_URL` em `web/index.html`, suba para um bucket S3 privado e publique via **CloudFront** com **OAC** e `Default root object = index.html`.
