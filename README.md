# 🛡️ Privacy Anonymizer for OpenWebUI

**Local anonymization for prompts before they reach the LLM provider**

<div style="display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 20px;">
  <img src="https://img.shields.io/badge/OpenWebUI-Filter-4A90D9?style=for-the-badge" alt="OpenWebUI Filter">
  <img src="https://img.shields.io/badge/Python-3.11+-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/LLM-OpenAI--compatible-412991?style=for-the-badge" alt="OpenAI-compatible">
  <img src="https://img.shields.io/badge/Privacy-Local%20only-2E7D32?style=for-the-badge" alt="Local only">
</div>

OpenWebUI filter that anonymizes chat messages before they are sent to the LLM provider and replaces the placeholders in the response with the original values. Anonymization uses a small local model with an OpenAI-compatible endpoint. Email addresses, phone numbers, IBANs, URLs, IP addresses and further structured identifiers such as credit cards, BIC, tax IDs, wallet addresses and secrets like passwords, API keys, tokens or connection strings are detected with regex rules and the local model. Special categories like health, religion or political opinion are detected by the local model. Implemented as an OpenWebUI function (filter type), no separate pipelines server is needed.

> ⚠️ **Attention**
> There is no guarantee that the filter detects all personal data. Small local models can miss entities or assign them incorrectly, and regex patterns cannot cover every format. Review the output and do not treat the filter as a substitute for a formal privacy review.

## ✨ Key Features

### 🕵️ Detection and Anonymization
- Names, organizations, addresses, identifiers, dates of birth, nationalities, marital status and special categories (health, religion, political opinion, union membership, sexual orientation, biometric and genetic data) are detected by a small local model
- Email addresses, phone numbers, IBANs (with checksum), URLs, IP addresses, credit card numbers (Luhn), BIC, tax IDs, account numbers, social security numbers, document numbers, license plates, MAC addresses, GPS coordinates, wallet addresses and usernames are detected deterministically with regex
- Passwords, API keys, tokens, connection strings and private keys are detected by pattern and label rules and additionally by the local model
- Entities are replaced with placeholders such as `[PERSON_1]` or `[EMAIL_1]`
- Mapping stays in the memory of the OpenWebUI worker, original values are never logged

### 🔄 Full Request Coverage
- `inlet`: anonymizes chat messages (user, assistant, system) and protects RAG and web search query generation
- `request`: anonymizes content added after the `inlet`, including RAG context, attached files, web search results, tool results and follow-up calls in the tool loop
- `stream`: restores placeholders in every SSE chunk, including placeholders split across chunk boundaries
- `outlet`: restores placeholders in the finished response, including the structured `output` format of newer OpenWebUI versions

### 🧩 Operation
- Single OpenWebUI function (filter), no separate service or additional container
- Works with any OpenAI-compatible local endpoint, for example Ollama, LM Studio or vLLM
- Fail-closed by default: `error_mode=block` aborts the request when anonymization fails
- Optional debug block with the anonymized prompt and placeholder mapping
- Already scanned texts are recognized by a hash and not sent to the local model again

### 🏷️ Placeholders
- Numbering follows the order of first occurrence in the text
- Existing placeholders are protected and not replaced again
- A short system hint tells the main model to keep placeholders unchanged
- Case and separator variants such as `[person 1]` are restored tolerantly

## 🚀 Quick Start

### Prerequisites
- OpenWebUI with functions enabled (default). The hooks are aligned with the OpenWebUI main branch (as of December 2026).
- A small local LLM endpoint, OpenAI-compatible, for example Ollama, LM Studio or vLLM.
- Recommended: instruct model with 2 to 8 billion parameters and good German, for example Qwen2.5-3B-Instruct or Qwen2.5-7B-Instruct. For reasoning models (Qwen3) disable thinking mode, see valve `extra_body`.

Example endpoint (Ollama):
- Endpoint: `http://<host>:11434/v1/chat/completions`
- Model name: for example `qwen2.5:3b`

Check reachability:

```bash
curl -s http://<host>:11434/v1/models
```

### 🛠️ Installation

1. In OpenWebUI open **Workspace > Functions > New Function** (plus icon). Enter a name, for example `Privacy Anonymizer`, and create it.
2. Replace the editor content with the complete content of `privacy_anonymizer.py` and save.
3. Enable the function with the toggle in the function list. Enable the global toggle or attach the filter to specific models under **Workspace > Models > model > Functions**.
4. Open the valves (gear icon) and set `anonymizer_url` and `anonymizer_model` to the local endpoint. Set `anonymizer_api_key` if the endpoint requires a bearer token.

No shell script or API key is needed for the Web UI installation.

## 📁 Files

- `privacy_anonymizer.py`: the OpenWebUI function (filter), paste into the Web UI
- `test_pipeline.py`: local tests with a fake OpenAI server, no OpenWebUI needed

## ⚙️ Valves

| Valve | Default | Meaning |
| --- | --- | --- |
| `priority` | `0` | Sort order, lower runs earlier |
| `enabled` | `true` | Filter enabled |
| `anonymizer_url` | `http://127.0.0.1:8080/v1/chat/completions` | OpenAI-compatible chat completions endpoint |
| `anonymizer_model` | `qwen2.5-3b-instruct` | Model name for anonymization |
| `anonymizer_api_key` | empty | Optional bearer token |
| `timeout_seconds` | `60` | Timeout per call |
| `error_mode` | `block` | `block`: abort the request, `regex_only`: regex detection only, `passthrough`: send unchanged |
| `enabled_categories` | all categories listed below | Active categories |
| `anonymize_system` | `true` | Also anonymize system messages (needed for RAG context in system messages) |
| `anonymize_request` | `true` | Also anonymize content added after the `inlet` (RAG, files, web search, tool results) |
| `add_placeholder_hint` | `true` | Append the hint to the main model |
| `show_status` | `true` | Show a short status message with counts per category |
| `debug_prompt` | `false` | Append the anonymized prompt and mapping to the response as a collapsible debug block |
| `debug_max_chars` | `20000` | Maximum characters of the debug prompt block, `0` = unlimited |
| `max_chars_per_call` | `6000` | Text length per anonymizer call, longer texts are chunked |
| `max_chars_total` | `60000` | Total limit per hook call, `0` = unlimited |
| `json_mode` | `true` | Use `response_format=json_object`, retries automatically without it on error |
| `max_output_tokens` | `1024` | Maximum response length of the anonymizer |
| `extra_body` | `{}` | Extra JSON fields for the request, for example `{"chat_template_kwargs": {"enable_thinking": false}}` |

## 🏷️ Categories and Placeholders

### 🧠 Local Model Categories

| Category | Data | Placeholder |
| --- | --- | --- |
| `PERSON` | Names and salutations of people | `[PERSON_1]` |
| `ORGANIZATION` | Companies, authorities, clubs, universities, customers and suppliers | `[ORGANIZATION_1]` |
| `ADDRESS` | Streets, house numbers, postal codes, cities and countries | `[ADDRESS_1]` |
| `ID` | Customer, employee, contract, invoice, case and reference numbers | `[ID_1]` |
| `SECRET` | Passwords, API keys, tokens, connection strings and private keys | `[SECRET_1]` |
| `DOB` | Dates of birth | `[DOB_1]` |
| `NATIONALITY` | Nationality or citizenship | `[NATIONALITY_1]` |
| `MARITAL` | Marital status | `[MARITAL_1]` |
| `HEALTH` | Health data, diagnoses, disabilities and medical conditions | `[HEALTH_1]` |
| `RELIGION` | Religion or worldview | `[RELIGION_1]` |
| `POLITICAL` | Political opinions or party membership | `[POLITICAL_1]` |
| `UNION` | Trade union membership | `[UNION_1]` |
| `SEXUAL` | Sexual orientation | `[SEXUAL_1]` |
| `BIOMETRIC` | Biometric data | `[BIOMETRIC_1]` |
| `GENETIC` | Genetic data | `[GENETIC_1]` |

### 🔎 Regex Categories

| Category | Data | Placeholder |
| --- | --- | --- |
| `EMAIL` | Email addresses | `[EMAIL_1]` |
| `PHONE` | Phone and mobile numbers | `[PHONE_1]` |
| `IBAN` | IBANs with checksum validation | `[IBAN_1]` |
| `URL` | Links with `http://`, `https://` or `www.` | `[URL_1]` |
| `IP` | IPv4 and IPv6 addresses | `[IP_1]` |
| `CARD` | Credit card numbers with Luhn validation | `[CARD_1]` |
| `BIC` | BIC/SWIFT with label | `[BIC_1]` |
| `TAX_ID` | German VAT ID (`DE` plus 9 digits) and labeled tax numbers | `[TAX_ID_1]` |
| `ACCOUNT` | Bank account numbers with label | `[ACCOUNT_1]` |
| `SSN` | Social security or pension numbers with label | `[SSN_1]` |
| `DOC_ID` | ID card or passport numbers with label | `[DOC_ID_1]` |
| `PLATE` | German license plates | `[PLATE_1]` |
| `MAC` | MAC addresses | `[MAC_1]` |
| `GEO` | GPS coordinates with label or degree format | `[GEO_1]` |
| `WALLET` | Bitcoin and Ethereum wallet addresses | `[WALLET_1]` |
| `USER` | @handles and labeled usernames | `[USER_1]` |
| `SECRET` | Common secret patterns and labels (also detected by the local model) | `[SECRET_1]` |

Numbering follows the order of first occurrence in the text. The hint to the main model says that personal data has been replaced with placeholders and that they must be kept unchanged.

## 🐞 Debugging

Enable the valve `debug_prompt` to inspect what is sent to the LLM provider. The filter then appends a collapsible block named **Anonymized prompt (debug)** to each assistant response. The block contains:

- the model name
- the placeholder mapping
- the complete anonymized message list of the last model request, including RAG context and tool results

The block is only displayed in the chat. Before the next request, the filter removes it from the message history, so it is never sent to the model. `debug_max_chars` limits the size of the block, `0` means unlimited.

## 📋 Limits and Notes

- Covered: text content from chat messages (user, assistant, system), RAG context (also when appended as a system message or to the last user message), web search results in the context, tool results and follow-up calls in the tool loop. Bare IPv4 and IPv6 addresses are replaced as `IP`; an IP inside a URL is covered by the `URL` placeholder.
- Not covered: images, audio and other non-text message parts, contents of tool definitions and `tool_calls` arguments. If a tool needs real values instead of placeholders (for example sending an email to `[EMAIL_1]`), the call may fail. Placeholders in reasoning content (`reasoning_content`) are not restored.
- RAG and web search queries are generated from the already anonymized messages because `inlet` runs before query generation. This protects the queries but can reduce result quality when names or companies go into the search as placeholders.
- OpenWebUI tasks such as title, tag, follow-up and search query generation do not pass through function filters and can send the original text to the respective task model. Therefore point the task models in the admin settings under Models to a local model or disable the tasks.
- The full history is anonymized again for every request because stored assistant answers contain the original values.
- IPv4 detection also matches version numbers with four numeric parts. If this is a problem for your texts, disable the `IP` category via `enabled_categories`.
- Context-based regex categories (`BIC`, `TAX_ID`, `ACCOUNT`, `SSN`, `DOC_ID`, `USER` and `GEO`) are only detected with a matching label or format. Unlabeled values can be missed. `PLATE` uses a pattern match and can produce false positives.
- The local model categories, especially the special categories (`HEALTH`, `RELIGION`, `POLITICAL`, `UNION`, `SEXUAL`, `BIOMETRIC`, `GENETIC`), depend on the quality of the small model. Check them with your own texts.
- `SECRET` detection combines pattern and label rules with the local model. Common formats such as labeled passwords and API keys, Bearer tokens, known key prefixes, connection URIs, ADO.NET-style connection strings and private key blocks are detected deterministically. The local model can also catch secrets described in natural language, but both paths can miss unusual formats.
- There is no guarantee that the filter finds every entity. Small models can miss names, organizations, addresses or identifiers, and regex patterns cannot cover every format. Check the quality for names, organizations, addresses and IDs with your own texts. `error_mode=block` prevents unredacted content from being sent when the anonymizer fails.
- If `max_chars_total` is exceeded, `block` aborts the respective hook call with a message. This can happen with large RAG or tool context. Raise the limit, adjust `max_chars_per_call` or set `error_mode=regex_only`.
- If the main model alters placeholders (for example removes brackets), they cannot be restored. Case and separators (`[person 1]`) are handled tolerantly.
- The mapping lives only in the RAM of the OpenWebUI worker, with a 30 minute TTL. Original values are not logged; the status message only shows counts per category.
- Not a substitute for a formal privacy review.

## 🧪 Tests

```bash
python3 test_pipeline.py
```

The tests start a fake OpenAI server and check regex detection for all categories, a full inlet-stream-outlet run with placeholders split across chunk boundaries, non-streaming restoration, error modes, JSON mode fallback, chunking of long texts, multimodal messages, the `request` hook with RAG context, tool results, reused mapping, hash cache, placeholder guard and limit, the debug prompt block including its removal from the history, and the structured `output` format of newer OpenWebUI versions.

## 🤝 Contributing

Contributions are welcome! For code changes by third parties, please coordinate with me via email at mail@s1t5.dev before making any changes.

You can also:
- Open an issue for bug reports or feature requests
- Submit a pull request for improvements
- Help improve the documentation

## 💖 Support the Project

If you find this project useful and would like to support its continued development, you can buy me a coffee! Your support helps me dedicate more time and resources to improving the project and adding new features. Financial support is not required, but it is greatly appreciated.

<a href="https://www.buymeacoffee.com/s1t5" target="_blank"><img src="https://img.shields.io/badge/Buy%20Me%20a%20Coffee-s1t5-FFDD00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black" alt="Buy Me a Coffee"></a>
<a href="https://ko-fi.com/s1t5dev" target="_blank"><img src="https://img.shields.io/badge/Ko--Fi-s1t5dev-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white" alt="Ko-fi"></a>
<a href="https://github.com/sponsors/s1t5" target="_blank"><img src="https://img.shields.io/badge/GitHub%20Sponsors-s1t5-FF9A00?style=for-the-badge&logo=github-sponsors&logoColor=white" alt="GitHub Sponsors"></a>

---

📄 *License: GNU GENERAL PUBLIC LICENSE Version 3 (see LICENSE file)*
