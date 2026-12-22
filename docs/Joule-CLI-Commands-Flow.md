# Joule Studio CLI: every command used to build the Product Availability agent

These are the commands from the build session, verbatim and in the order they ran, up to the first deployment.
Exploratory commands are included too. Steps that were not shell commands (network settings, files written, questions asked) appear as notes.

Shell helper used throughout (written in step 2):

```bash
# /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh
export PATH=/opt/node24/bin:$PATH NODE_USE_ENV_PROXY=1
```

## 1. Install the Joule Studio CLI

Check the workspace, install `@sap/joule-studio-cli`, and inspect its commands and schemas.

**1.** Check workspace and whether Joule CLI is available

```bash
ls -la /home/user; which joule node npm; npm view @sap/joule-studio-cli name version description 2>&1 | head -5
```

**2.** *Note:* asked for the use case (answer: Product availability) and scope (answer: Build and deploy).

**3.** Install the Joule CLI and show its commands

```bash
cd /tmp/claude-0/s/995383252794/scratchpad && npm i -g @sap/joule-studio-cli 2>&1 | tail -3; joule --help 2>&1 | head -60
```

**4.** Inspect the CLI package, login and lint options, and schemas

```bash
D=$(npm root -g)/@sap/joule-studio-cli; ls $D; cat $D/README.md 2>/dev/null | head -80; joule login --help; joule lint --help; find $D -iname "*schema*" -not -path "*/node_modules/*" | head -30
```

**5.** Read rest of README and list dist contents

```bash
D=$(npm root -g)/@sap/joule-studio-cli; sed -n 80,200p $D/README.md; ls -R $D/dist | head -60; du -sh $D/dist
```

**6.** List bundled schemas and lint/compile modules

```bash
D=$(npm root -g)/@sap/joule-studio-cli/dist; ls -R $D/schemas; ls $D/commonjs/lint $D/commonjs/compile
```

**7.** Read the assistant and dialog function schemas

```bash
D=$(npm root -g)/@sap/joule-studio-cli/dist; cd $D/schemas; wc -c *; cat da.sapdas.schema.json; echo ====; cat dialog_function_resource.schema.json | head -c 20000
```

**8.** List linter rules and capability-related keys

```bash
D=$(npm root -g)/@sap/joule-studio-cli/dist/commonjs/lint/linter; ls -R $D | head -80; grep -rhoE '"(capability|scenario|function)[a-z_]*"' $D --include=*.js | sort | uniq -c | sort -rn | head -40
```

**9.** Read lint rule names and scenario content parsing

```bash
D=$(npm root -g)/@sap/joule-studio-cli/dist/commonjs; ls $D/lint/linter/rules; cat $D/lint/linter/contents/scenarioContent.js | head -80; cat $D/lint/lintHelpers.js | head -80
```

**10.** Read the main lint rules to learn file structure

```bash
D=$(npm root -g)/@sap/joule-studio-cli/dist/commonjs/lint/linter/rules; for f in capabilityRule authCheck noHardCodedUrlRule odataRequestPaginationRule annotationUsedRule; do echo "=== $f"; sed -n '1,200p' $D/$f.js | grep -v sourceMappingURL | head -90; done
```

**11.** Look for capability schemas in the CLI core package

```bash
C=$(npm root -g)/@sap/joule-studio-cli/node_modules/@sap; ls $C; find $C -name "*.json" -path "*schema*" | head; grep -rlE "capability.sapdas|system_aliases|odata-batch" $C --include=*.js | head
```

**12.** Read capability info loader and test scenario schema

```bash
C=$(npm root -g)/@sap/joule-studio-cli/node_modules/@sap/joule-studio-cli-core/dist; ls $C/schemas; cat $C/commonjs/base/capability/capabilityInfo.js | grep -v sourceMapping | head -80; cat $C/schemas/test_scenario.schema.json
```

**13.** List every command the CLI registers, including post-login ones

```bash
D=$(npm root -g)/@sap/joule-studio-cli/dist/commonjs; grep -rhoE "\.command\(['\"][a-z-]+" $D | sort -u; grep -rhoE "(generate|scaffold|init|create)[A-Za-z]*Command" $D | sort -u | head
```

**14.** Find command names and SSO passcode login handling

```bash
D=$(npm root -g)/@sap/joule-studio-cli/dist/commonjs; grep -rn "createCommand" $D --include=*.js | head; grep -rhoE "new Command\(['\"][a-z-]+['\"]|createCommand\(['\"][a-z-]+['\"]" $D -r | sort -u; grep -rn "sso-passcode\|ssoPasscode" $D/auth/loginCommand.js | head
```

**15.** Read login command options and required fields

```bash
D=$(npm root -g)/@sap/joule-studio-cli/dist/commonjs; sed -n 100,220p $D/auth/loginCommand.js
```

**16.** Find how the CLI handles issuerUrl and appTid login URLs

```bash
C=$(npm root -g)/@sap/joule-studio-cli/node_modules/@sap/joule-studio-cli-core/dist/commonjs; grep -rln "issuerUrl\|appTid\|app_tid" $C | head; grep -rn "issuerUrl\|appTid" $C --include=*.js | head -40
```

**17.** Read the PKCE SSO login flow and config handling

```bash
C=$(npm root -g)/@sap/joule-studio-cli/node_modules/@sap/joule-studio-cli-core/dist/commonjs/auth; sed -n 40,180p PKCEAuthorizationCodeFlow.js; sed -n 380,430p authConfig.js
```

**18.** Read the PKCE SSO login flow and config handling

```bash
cd $(npm root -g)/@sap/joule-studio-cli/node_modules/@sap/joule-studio-cli-core/dist/commonjs/auth && sed -n 40,180p PKCEAuthorizationCodeFlow.js && sed -n 380,430p authConfig.js
```

**19.** Test network reach to Joule API and IAS, check SSO redirect

```bash
curl -s -o /dev/null -w "%{http_code}\n" --max-time 15 "https://api.us10.studio.joule.cloud.sap/cli/v1" ; curl -s -o /dev/null -w "%{http_code}\n" --max-time 15 https://aidfn5jwx.accounts.ondemand.com/ ; cd $(npm root -g)/@sap/joule-studio-cli/node_modules/@sap/joule-studio-cli-core/dist/commonjs/auth && grep -n "getRedirectUri\|localhost\|127.0.0.1\|open(" authConfig.js authManager.js | head -20
```

**20.** Check SSO redirect URI and local callback server

```bash
cd $(npm root -g)/@sap/joule-studio-cli/node_modules/@sap/joule-studio-cli-core/dist/commonjs/auth && sed -n 120,135p authConfig.js; grep -rn "createServer\|listen(\|paste\|prompt" authManager.js authConfig.js | head
```

## 2. Log in to Joule Studio

Open the network to the Joule Studio API and the IAS tenant, then log in with `jl`. The first try used the legacy `joule` command; `jl` needs Node 24 and the proxy setting `NODE_USE_ENV_PROXY=1`. The `code=` and `state=` values from the browser callbacks are redacted.

**21.** *Note:* read the environment's network settings.

**22.** *Note:* added `api.us10.studio.joule.cloud.sap, aidfn5jwx.accounts.ondemand.com` to the environment's network allowlist (approved by the user).

**23.** Start Joule SSO login and capture the sign-in URL

```bash
mkdir -p /home/user/joule-product-availability && cd /home/user/joule-product-availability && (timeout 600 joule login --sso -e --apiurl "https://api.us10.studio.joule.cloud.sap/cli/v1?appTid=5eef83a7-47c1-42bc-87fa-5c598f5cbabd&issuerUrl=https%3A%2F%2Faidfn5jwx.accounts.ondemand.com&clientId=d5d6768c-a898-477a-8243-32b4e7167bfa" > /tmp/claude-0/s/995383252794/scratchpad/login.log 2>&1 &) ; sleep 15; cat /tmp/claude-0/s/995383252794/scratchpad/login.log
```

**24.** Check what the Joule API URL returns

```bash
curl -s -D - -o /tmp/claude-0/s/995383252794/scratchpad/api.html --max-time 20 "https://api.us10.studio.joule.cloud.sap/cli/v1?appTid=5eef83a7-47c1-42bc-87fa-5c598f5cbabd&issuerUrl=https%3A%2F%2Faidfn5jwx.accounts.ondemand.com&clientId=d5d6768c-a898-477a-8243-32b4e7167bfa" | head -20; head -c 1500 /tmp/claude-0/s/995383252794/scratchpad/api.html
```

**25.** Check available Joule CLI versions

```bash
npm view @sap/joule-studio-cli versions --json | tail -5; npm view @sap/joule-studio-cli dist-tags; npm ls -g @sap/joule-studio-cli
```

**26.** Upgrade CLI to 2.0.4 and look for issuerUrl support

```bash
npm i -g @sap/joule-studio-cli@2.0.4 2>&1 | tail -1; joule -V; grep -rln "issuerUrl" $(npm root -g)/@sap/joule-studio-cli/ | head
```

**27.** Show 2.0.4 help and README login/generation notes

```bash
D=$(npm root -g)/@sap/joule-studio-cli; joule --help 2>&1 | head -40; grep -n -i "issuerUrl\|login\|generate\|studio" $D/README.md | head -40
```

**28.** Read the jl CLI docs and login help

```bash
D=$(npm root -g)/@sap/joule-studio-cli; sed -n 100,175p $D/README.md; jl --help 2>&1 | head -50; jl login --help 2>&1
```

**29.** Start jl login and capture the browser sign-in URL

```bash
cd /home/user/joule-product-availability; L=/tmp/claude-0/s/995383252794/scratchpad/jl-login.log; (timeout 900 jl login "https://api.us10.studio.joule.cloud.sap/cli/v1?appTid=5eef83a7-47c1-42bc-87fa-5c598f5cbabd&issuerUrl=https%3A%2F%2Faidfn5jwx.accounts.ondemand.com&clientId=d5d6768c-a898-477a-8243-32b4e7167bfa" > $L 2>&1 < /dev/null &); sleep 12; cat $L
```

**30.** Forward the sign-in callback to the waiting jl login

```bash
curl -s --noproxy 127.0.0.1 --max-time 30 "http://127.0.0.1:36933/callback?code=<redacted>&iss=https%3A%2F%2Faidfn5jwx.accounts.ondemand.com&state=<redacted>" | head -c 400; echo; sleep 5; cat /tmp/claude-0/s/995383252794/scratchpad/jl-login.log; jl info 2>&1 | head
```

**31.** Read proxy notes for Node fetch

```bash
grep -n -i -A6 "node\|fetch\|undici" /root/.ccr/README.md | head -60; env | grep -i -E "proxy|NODE_" | sed 's/=.*@/=***@/'
```

**32.** Install Node 24 and the Joule CLI under it

```bash
cd /tmp/claude-0/s/995383252794/scratchpad && V=$(curl -s https://nodejs.org/dist/index.json | python3 -c "import json,sys;print(next(r['version'] for r in json.load(sys.stdin) if r['version'].startswith('v24.')))") && echo $V && curl -sO https://nodejs.org/dist/$V/node-$V-linux-x64.tar.xz && mkdir -p /opt/node24 && tar -xJf node-$V-linux-x64.tar.xz -C /opt/node24 --strip-components=1 && /opt/node24/bin/node -v && PATH=/opt/node24/bin:$PATH npm i -g @sap/joule-studio-cli@2.0.4 2>&1 | tail -1 && PATH=/opt/node24/bin:$PATH NODE_USE_ENV_PROXY=1 jl info
```

**33.** Restart jl login with proxy enabled on Node 24

```bash
L=/tmp/claude-0/s/995383252794/scratchpad/jl-login2.log; (cd /home/user/joule-product-availability && PATH=/opt/node24/bin:$PATH NODE_USE_ENV_PROXY=1 timeout 900 jl login "https://api.us10.studio.joule.cloud.sap/cli/v1?appTid=5eef83a7-47c1-42bc-87fa-5c598f5cbabd&issuerUrl=https%3A%2F%2Faidfn5jwx.accounts.ondemand.com&clientId=d5d6768c-a898-477a-8243-32b4e7167bfa" > $L 2>&1 < /dev/null &); sleep 10; cat $L
```

**34.** *Note:* asked the user to sign in again in the browser and paste the callback URL.

**35.** Forward the new callback and check login status

```bash
curl -s --noproxy 127.0.0.1 --max-time 30 -o /dev/null -w "%{http_code}\n" "http://127.0.0.1:37061/callback?code=<redacted>&iss=https%3A%2F%2Faidfn5jwx.accounts.ondemand.com&state=<redacted>"; sleep 8; tail -5 /tmp/claude-0/s/995383252794/scratchpad/jl-login2.log; PATH=/opt/node24/bin:$PATH NODE_USE_ENV_PROXY=1 jl info 2>&1
```

## 3. Create the solution, assets and Joule Studio skills

Search the tenant catalogue, then generate the solution, an MCP server asset and an agent asset, and install the Joule Studio skills for Claude Code.

**36.** Show browse, solution, asset create and init options

```bash
cat > /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh <<'EOF'
export PATH=/opt/node24/bin:$PATH NODE_USE_ENV_PROXY=1
EOF
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; jl browse --help; jl solution --help; jl asset create --help; jl init --help
```

**37.** Search tenant catalog for stock APIs, MCP servers, agents

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; jl browse api -q "check material stock availability by plant" 2>&1 | head -20; echo ---; jl browse mcp --search stock 2>&1 | head; jl browse mcp --search product 2>&1 | head; echo ---; jl browse sap-agent 2>&1 | head -30; echo ---; jl solution list 2>&1 | head
```

**38.** Show options for creating solution, MCP server and agent

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; jl solution create --help; jl asset create mcp-server --help; jl asset create agent --help
```

**39.** Generate solution, MCP server and agent assets, set up skills

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability && jl solution create -n product-availability -d "Joule agent that answers product availability and stock questions from SAP S/4HANA (Material Stock API)." && jl asset create mcp-server -n material-stock-mcp && jl asset create agent -n product-availability-agent && jl init claude . && find . -type f -not -path "./.claude/skills/*/references/*" | sort | head -80
```

**40.** Show generated solution, asset files and skill sizes

```bash
cd /home/user/joule-product-availability; cat solution.yaml assets/*/asset.yaml; head -c 600 assets/material-stock-mcp/mcp-translation/*.json; echo; cat .mcp.json; wc -l .claude/skills/*/SKILL.md
```

**41.** *Note:* read `.claude/skills/setup-solution/SKILL.md`.

**42.** Read the Joule CLI skill and start of intent analysis skill

```bash
cd /home/user/joule-product-availability/.claude/skills; cat joule-studio-cli/SKILL.md; sed -n 1,140p intent-analysis/SKILL.md
```

**43.** List tools exposed by the Joule Studio MCP server

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; jl mcp --help; cat > /tmp/claude-0/s/995383252794/scratchpad/mcpcall.mjs <<'EOF'
// Minimal stdio MCP client for `jl mcp start`: node mcpcall.mjs list | node mcpcall.mjs call <tool> '<json-args>'
import { spawn } from 'node:child_process';
const [,, mode, tool, args] = process.argv;
const p = spawn('jl', ['mcp', 'start'], { stdio: ['pipe', 'pipe', 'inherit'] });
let buf = '', id = 0; const pending = new Map();
p.stdout.on('data', d => { buf += d; let i; while ((i = buf.indexOf('\n')) >= 0) { const line = buf.slice(0, i); buf = buf.slice(i + 1); if (!line.trim()) continue; const m = JSON.parse(line); if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); } } });
const rpc = (method, params) => new Promise(r => { const n = ++id; pending.set(n, r); p.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: n, method, params }) + '\n'); });
await rpc('initialize', { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'cli', version: '1' } });
p.stdin.write(JSON.stringify({ jsonrpc: '2.0', method: 'notifications/initialized' }) + '\n');
const r = mode === 'list' ? await rpc('tools/list', {}) : await rpc('tools/call', { name: tool, arguments: JSON.parse(args || '{}') });
if (mode === 'list') for (const t of r.result.tools) console.log(`- ${t.name}: ${(t.description||'').split('\n')[0].slice(0,160)}\n    args: ${JSON.stringify(t.inputSchema?.properties ? Object.keys(t.inputSchema.properties) : [])}`);
else console.log(JSON.stringify(r.result ?? r.error, null, 1));
p.kill(); process.exit(0);
EOF
timeout 120 node /tmp/claude-0/s/995383252794/scratchpad/mcpcall.mjs list
```

## 4. Intent analysis: check for live data, process mapping, fit-gap

Before building anything, check through Joule Studio's ibd MCP server that the Material Stock API returns live data from S/4HANA Cloud. Then map the use case to SAP business processes and run fit-gap. The results went into `intent.md`.

**48.** Check for existing SAP MCP servers for stock APIs

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; S=/tmp/claude-0/s/995383252794/scratchpad; M="timeout 300 node $S/mcpcall.mjs call"
for o in sap.s4:apiResource:API_MATERIAL_STOCK_SRV:v1 sap.s4:apiResource:OP_API_MATERIAL_STOCK_SRV:v1 sap.s4:apiResource:CE_API_PRODUCT_AVAILY_INFO_0001:v1 sap.s4:apiResource:OP_API_PRODUCT_AVAILY_INFO_0001:v1; do echo "== $o"; $M ibd-mcp__get_mcp "{\"ordId\":\"$o\"}" | head -c 1500; echo; done
```

**49.** Test live call to Material Stock API via Business Connector

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; S=/tmp/claude-0/s/995383252794/scratchpad; M="timeout 300 node $S/mcpcall.mjs call"
for o in sap.s4:apiResource:API_MATERIAL_STOCK_SRV:v1 sap.s4:apiResource:OP_API_MATERIAL_STOCK_SRV:v1; do echo "== $o"; $M ibd-mcp__call_business_api "{\"ordId\":\"$o\",\"path\":\"/A_MatlStkInAcctMod\",\"query\":{\"\$top\":\"3\"}}" | head -c 1500; echo; done
```

**50.** Retry live Material Stock API call with string query

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; S=/tmp/claude-0/s/995383252794/scratchpad; M="timeout 300 node $S/mcpcall.mjs call"
for o in sap.s4:apiResource:API_MATERIAL_STOCK_SRV:v1 sap.s4:apiResource:OP_API_MATERIAL_STOCK_SRV:v1; do echo "== $o"; $M ibd-mcp__call_business_api "{\"ordId\":\"$o\",\"path\":\"/A_MatlStkInAcctMod\",\"query\":\"\$top=3&\$format=json\"}" | head -c 2000; echo; done
```

**51.** Map use case to SAP business process hierarchy

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; S=/tmp/claude-0/s/995383252794/scratchpad; M="timeout 500 node $S/mcpcall.mjs call"
$M ibd-mcp__sap_knowledge_graph_bp_mapping '{"query":"Sales reps and customer service agents need to quickly check product (material) stock availability by plant and storage location in SAP S/4HANA Cloud through a conversational Joule agent instead of opening Fiori apps."}' > $S/bp.json; python3 -c "import json;d=json.load(open('$S/bp.json'));print(d['content'][0]['text'][:4000])"
```

**52.** Run Joule Studio fit-gap analysis for the use case

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; S=/tmp/claude-0/s/995383252794/scratchpad; M="timeout 580 node $S/mcpcall.mjs call"
$M ibd-mcp__sap_knowledge_graph_fit_gap '{"bp_ids":["BPS-353","BPS-342"],"business_challenge":"Sales reps and customer service agents need to quickly check product (material) stock availability by plant and storage location in SAP S/4HANA Cloud through a conversational Joule agent instead of opening Fiori apps."}' > $S/fitgap.json; python3 -c "import json;d=json.load(open('$S/fitgap.json'));print(d['content'][0]['text'][:6000])"
```

**53.** *Note:* wrote `intent.md` from the process-mapping and fit-gap results.

**54.** Read the MCP translation file skill

```bash
cd /home/user/joule-product-availability/.claude/skills; sed -n 1,372p mcp-translation-file/SKILL.md | head -200
```

## 5. Generate the MCP server from the API spec

Download the EDMX spec, let Joule Studio generate the MCP translation, validate it, keep a full tool backup and prune it to read-only stock tools.

**55.** List backend MCP servers and jl mcp call usage

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; jl mcp list 2>&1 | head; jl mcp call --help 2>&1 | head -30
```

**58.** Download the Material Stock API EDMX spec via Joule Studio

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; mkdir -p specification/product-availability-agent/api-specs; jl mcp call ibd-mcp-server sap_knowledge_graph_api_schema_download ordId=sap.s4:apiResource:API_MATERIAL_STOCK_SRV:v1 type=OData fileType=EDMX > /tmp/claude-0/s/995383252794/scratchpad/dl.out 2>&1; head -c 1500 /tmp/claude-0/s/995383252794/scratchpad/dl.out; echo; wc -c /tmp/claude-0/s/995383252794/scratchpad/dl.out
```

**59.** Generate MCP translation from the stock API spec with Joule Studio

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; A=specification/product-availability-agent; O=$A/mcps/material-stock; mkdir -p $O; cp /tmp/claude-0/s/995383252794/scratchpad/dl.out $A/api-specs/API_MATERIAL_STOCK_SRV.edmx; cp $A/api-specs/API_MATERIAL_STOCK_SRV.edmx $O/api-spec.edmx
jl mcp call ibd-mcp-server mcp_builder_generate_translation spec="$(cat $O/api-spec.edmx)" apiType=edmx apiOrdId=sap.s4:apiResource:API_MATERIAL_STOCK_SRV:v1 > $O/translation.json 2>$O/err.txt; echo exit=$?; cat $O/err.txt; jq -e '.isError == true' $O/translation.json && jq -r '.content[0].text' $O/translation.json; jq '{v:.mcpTranslationVersion, keys:keys, tools:[.tools[]|{name, d:(.description|.[0:90])}]}' $O/translation.json
```

**60.** Validate translation, write tool backup, read pruning rules

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; O=specification/product-availability-agent/mcps/material-stock; rm -f $O/err.txt
jl mcp call ibd-mcp-server mcp_builder_validate_translation translation="$(cat $O/translation.json)" > /tmp/claude-0/s/995383252794/scratchpad/val.json; head -c 400 /tmp/claude-0/s/995383252794/scratchpad/val.json; echo
jq '.tools' $O/translation.json > $O/.tool-list.json; ls -la $O; sed -n 200,372p .claude/skills/mcp-translation-file/SKILL.md
```

**61.** Validate, prune to read-only stock tools, run post-checks

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability/specification/product-availability-agent/mcps && mv material-stock API_MATERIAL_STOCK_SRV && cd API_MATERIAL_STOCK_SRV
jl mcp call ibd-mcp-server mcp_builder_validate_translation translation="$(cat translation.json)" spec="$(cat api-spec.edmx)" > /tmp/claude-0/s/995383252794/scratchpad/val.json; head -c 300 /tmp/claude-0/s/995383252794/scratchpad/val.json; echo
jq --argjson keep '["list_a_matlstkinacctmod_for_api_material_stock_srv","get_a_matlstkinacctmod_for_api_material_stock_srv","count_a_matlstkinacctmod_for_api_material_stock_srv","list_a_materialstock_for_api_material_stock_srv","get_a_materialstock_for_api_material_stock_srv","count_a_materialstock_for_api_material_stock_srv","list_to_matlstkinacctmod_in_a_materialstock","count_to_matlstkinacctmod_in_a_materialstock","get_to_materialstock_in_a_matlstkinacctmod"]' '.tools |= map(select((.name as $n | $keep | index($n)) or (.odataType != null and (.odataType | (has("entitySet") or has("operation")) | not))))' translation.json > /tmp/claude-0/s/995383252794/scratchpad/tp.json && mv /tmp/claude-0/s/995383252794/scratchpad/tp.json translation.json
echo "kept $(jq '.tools|length' translation.json) / $(jq length .tool-list.json)"; jq -r '.tools[].name' translation.json
comm -23 <(jq -r '.[] | select(.odataType != null and (.odataType | (has("entitySet") or has("operation")) | not)) | .name' .tool-list.json | sort -u) <(jq -r '.tools[] | select(.odataType != null and (.odataType | (has("entitySet") or has("operation")) | not)) | .name' translation.json | sort -u); echo "infra-check done"; jq -r '.target.type, .target.ordId' translation.json; jq '.serverInfo' translation.json; ls -A
```

## 6. Generate the agent from the Joule Studio template

Build the MCP server asset, name the solution, copy the Joule Studio agent template, fill its placeholders and wire the agent to the MCP server.

**62.** Read agent skill and MCP server asset schema

```bash
cd /home/user/joule-product-availability/.claude/skills; cat agent/SKILL.md; ls agent agent/references 2>/dev/null; cat setup-solution/assets/mcp-server.json | head -80
```

**63.** Read agent setup and bootstrap references

```bash
cd /home/user/joule-product-availability/.claude/skills/agent; wc -l references/* assets/*; cat references/setup-solution.md; cat references/sap-agent-bootstrap.md
```

**64.** *Note:* read `.claude/skills/agent/references/sap-agent-bootstrap.md`.

**65.** Build MCP asset, rename solution, copy agent template

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; set -euo pipefail; cd /home/user/joule-product-availability
SFX=$(node -e "process.stdout.write(require('crypto').randomBytes(3).toString('hex').slice(0,5))"); SOL=product-availability-$SFX; MCP=sap-s4-material-stock-srv-mcp-server; AG=product-availability-agent; echo $SOL
rm -rf assets/material-stock-mcp
mkdir -p assets/$MCP/mcp-translation; cp -a specification/$AG/mcps/API_MATERIAL_STOCK_SRV/. assets/$MCP/mcp-translation/
cat > assets/$MCP/asset.yaml <<EOF
apiVersion: asset.sap/v1
kind: Asset
type: mcp-server

metadata:
  name: $MCP
  description: Exposes read-only SAP S/4HANA Cloud material stock (API_MATERIAL_STOCK_SRV) as MCP tools
  version: 1.0.0
  translation: mcp-translation/translation.json
  apiSpec: mcp-translation/api-spec.edmx

provides:
  apis:
    - name: $MCP
      kind: mcp-server
      ordId: customer.build:apiResource:$SOL.$MCP:v1

requires:
  - name: API_MATERIAL_STOCK_SRV
    kind: api
    ordId: sap.s4:apiResource:API_MATERIAL_STOCK_SRV:v1
EOF
cat > solution.yaml <<EOF
apiVersion: solution.sap/v1
kind: Solution
metadata:
  name: $SOL
  version: 1.0.0
  description: Joule agent that answers product availability and stock questions from SAP S/4HANA Cloud (Material Stock API).
assets:
  - ref: ./assets/$MCP/asset.yaml
  - ref: ./assets/$AG/asset.yaml
EOF
cd assets/$AG && cp -r /home/user/joule-product-availability/.claude/skills/agent/templates/. ./ && ls -A . app
```

**66.** Find template placeholders and read agent.py

```bash
cd /home/user/joule-product-availability/assets/product-availability-agent; grep -rn "{{" . | cut -c1-200; wc -l app/*.py; sed -n 1,200p app/agent.py
```

**67.** Fill agent template placeholders and check syntax

```bash
python3 - << 'PYEOF'
desc = "An AI agent that answers product availability questions by checking live material stock in SAP S/4HANA Cloud by plant, storage location and stock type"
sp = ("You are " + desc[0].lower() + desc[1:] + ". Help users with their requests.\\n\\n"
      "IMPORTANT: You MUST use tools to retrieve live data. Never fabricate, guess, or invent data. Relay tool errors verbatim without adding suggestions.\\n\\n"
      "## How to answer stock questions\\n"
      "- Use the A_MatlStkInAcctMod tools of the API_MATERIAL_STOCK_SRV MCP server. Filter by Material (and Plant / StorageLocation when the user gives them) and always use $top to limit results.\\n"
      "- InventoryStockType '01' is unrestricted-use stock (available). Other values: '02' quality inspection, '03' returns, '04' stock in transfer, '07' blocked. Report unrestricted stock as 'available'.\\n"
      "- Sum MatlWrhsStkQtyInMatlBaseUnit per plant and stock type, state the unit (MaterialBaseUnit), and offer a breakdown by storage location.\\n"
      "- If no records are returned, say the material has no stock for the given filters; do not guess.\\n"
      "- If the material number is missing, ask for it. Material numbers are case-sensitive (e.g. FG011).")
r = {
    "{{AGENT_TITLE}}": "Product Availability Agent",
    "{{AGENT_ID}}": "product-availability-agent",
    "{{AGENT_NAME}}": "product-availability-agent",
    "{{AGENT_SKILL_DESCRIPTION}}": desc,
    "{{AGENT_CARD_DESCRIPTION}}": desc,
    "[\"{{AGENT_TAGS}}\"]": '["product", "availability", "agent"]',
    "[\"{{AGENT_EXAMPLES}}\"]": '["How much stock of material FG011 do we have in plant 1010?", "Show the available stock of FG011 by storage location"]',
    "{{SYSTEM_PROMPT}}": sp,
}
for p in ["README.md", "app/main.py", "app/agent.py"]:
    t = open(p).read()
    for k, v in r.items(): t = t.replace(k, v)
    open(p, "w").write(t)
    print(f"Processed: {p}")
PYEOF
grep -rn "{{" . || echo "no placeholders left"; python3 -c "import ast;[ast.parse(open(f).read()) for f in ['app/main.py','app/agent.py']];print('syntax ok')"
```

**68.** Wire agent to MCP server and validate solution

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; SOL=$(yq -r .metadata.name solution.yaml 2>/dev/null || python3 -c "import yaml;print(yaml.safe_load(open('solution.yaml'))['metadata']['name'])"); echo $SOL
python3 - "$SOL" <<'EOF'
import sys, yaml
sol=sys.argv[1]; p='assets/product-availability-agent/asset.yaml'
d=yaml.safe_load(open(p))
d['metadata']['description']='Answers product availability questions with live material stock from SAP S/4HANA Cloud'
d['provides']['apis'][0]['ordId']=f'customer.build:apiResource:{sol}.product-availability-agent:v1'
d['requires']=[{'name':'sap-s4-material-stock-srv-mcp-server','kind':'mcp-server','ordId':f'customer.build:apiResource:{sol}.sap-s4-material-stock-srv-mcp-server:v1'}]
order=['apiVersion','kind','metadata','type','provides','container','requires','probes']
yaml.safe_dump({k:d[k] for k in order if k in d}, open(p,'w'), sort_keys=False)
EOF
cat assets/product-availability-agent/asset.yaml | head -25; jl solution validate 2>&1 | tail -30
```

## 7. Validate, build and deploy (first deployment)

**72.** Build and deploy the solution to Joule Studio

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; jl solution build 2>&1 | tail -5; jl solution deploy 2>&1 | tail -20
```

**73.** Poll deployment status until it finishes

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; echo '{ "solution_id": "ab53d938-8d19-41b4-b244-80c0de61a83d" }' > deploy_result.json; for i in $(seq 1 20); do out=$(jl solution deploy status ab53d938-8d19-41b4-b244-80c0de61a83d 2>&1); echo "$(date +%T) $(echo "$out" | tr '\n' ' ' | cut -c1-300)"; echo "$out" | grep -qiE "succeeded|success|failed|error|running.*ready|deployed" && break; sleep 30; done; echo; echo "$out"
```

**74.** Show full deployment status

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; jl solution deploy status ab53d938-8d19-41b4-b244-80c0de61a83d 2>&1
```

**75.** Show recent deployment job logs

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; jl solution deploy logs ab53d938-8d19-41b4-b244-80c0de61a83d --job c876e9a1-742f-4641-8fbf-bfaba5f7590b 2>&1 | tail -25
```

**76.** Check final deployment status

```bash
tail -12 /tmp/claude-0/-home-user/911674ec-23fc-5fc7-8c7b-76fedb9b8b40/tasks/bw5cyhliu.output; . /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; jl solution deploy status ab53d938-8d19-41b4-b244-80c0de61a83d 2>&1
```

**77.** Poll until deployment status leaves progressing

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; for i in $(seq 1 60); do s=$(jl solution deploy status ab53d938-8d19-41b4-b244-80c0de61a83d 2>&1 | awk '/Status:/{print $2; exit}'); echo "$(date +%T) $s"; [ "$s" != "progressing" ] && break; sleep 30; done; jl solution deploy status ab53d938-8d19-41b4-b244-80c0de61a83d 2>&1
```

**78.** Show latest deployment log lines

```bash
. /tmp/claude-0/s/995383252794/scratchpad/jlenv.sh; cd /home/user/joule-product-availability; jl solution deploy logs ab53d938-8d19-41b4-b244-80c0de61a83d --job c876e9a1-742f-4641-8fbf-bfaba5f7590b 2>&1 | tail -15 | cut -c1-300
```

**Note:** the deployment finished as `completed`. The solution ID is `ab53d938-8d19-41b4-b244-80c0de61a83d`.
