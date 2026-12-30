# 本地 PvP / 黄金竞技场脚本对手

> 面向玩家与维护者。配置文件：`server/config/pvp_bots.json`；只读工具：`server/tools/pvp_bots_cli.py`；包装脚本：`scripts\pvp-bots.ps1`。

## 1. 定位与边界

- 镜中之战（PvP）与黄金竞技场（Colosseum）的战斗由客户端执行，服务端负责**匹配、对手快照、随机种子、结算、历史与回放数据**；
- 因此“脚本对手”是**数据驱动的对手档案与匹配脚本**：定义对手身份、VP/段位、阵容、装备、等级、觉醒、祝福、增益与出现规则；服务端不接管客户端内的实时战斗 AI；
- 默认匹配来源为 **`bots_first`**：优先使用脚本对手；脚本全部不可用时才回退真实玩家/旧 AI 镜像；
- 脚本对手使用保留的合成 OwnerIndex 区间 `99000000–99999999` 与合成 InvenIndex，不写入真实账号、不进入真实排行榜。

## 2. 匹配来源

`matchmaking.pvp.source` 与 `matchmaking.colosseum.source` 可分别设置：

| 值 | 行为 |
|---|---|
| `bots_first`（默认） | 脚本对手优先；无可用脚本时回退真实玩家；仍无则回退旧 AI 镜像 |
| `auto` | 真实玩家优先；没有真实玩家时才用脚本对手；仍无则旧 AI 镜像（旧联机行为） |
| `bots_only` | 只使用脚本对手；脚本不可用时回退旧 AI 镜像，不回退真实玩家 |
| `players_only` | 关闭脚本对手，保持原有真实玩家/旧镜像逻辑 |

根级 `enabled: false` 等价于关闭脚本对手。修改默认配置文件或 `BD2_PVP_BOTS_CONFIG` 指向的自定义 JSON 即可；保存后服务端按文件 `mtime`/大小热加载，无需重启（首次加载新代码需重启一次服务端）。

## 3. 配置格式（`schema_version: 1`）

仅支持标准 JSON；以 `_` 开头的键视为注释忽略；未知的非 `_` 键会被校验报错。推荐先 `validate` 再使用。

### 3.1 根对象

```json
{
  "schema_version": 1,
  "enabled": true,
  "defaults": {
    "rotation": "weighted",
    "buff_stats": "caller",
    "battle_seed": {"strategy": "random", "min": 10000, "max": 999999}
  },
  "matchmaking": {
    "pvp": {"source": "bots_first"},
    "colosseum": {"source": "bots_first"}
  },
  "bots": []
}
```

- `rotation`：`weighted`（按权重随机）或 `round_robin`（按已结算场次轮换）；
- `buff_stats`：`caller`（继承调用者图鉴/增益属性）、显式数组（如 `[{"StatType": 2, "StatValue": 0.01}]`）或 `[]`；
- `battle_seed`：`random`（区间 `min`..`max`）或 `fixed`（固定 `value`）。

### 3.2 对手对象（`bots[]`）

| 字段 | 必填 | 说明 |
|---|---|---|
| `id` | 是 | 唯一标识（小写字母/数字/下划线） |
| `name` | 是 | 显示名 |
| `enabled` | 否 | 默认 `true` |
| `owner_index` | 是 | 保留区间 `99000000–99999999`，不可与真实账号冲突 |
| `user_id` | 否 | 显示给客户端的用户标识 |
| `enemy_exp` / `vp` / `rank` | 否 | 对手经验、展示 VP、展示段位 |
| `guild` | 否 | `{Id, Name, Icon, IconColor, Grade}`；`Id` 强制为 0 |
| `portrait_costume_id` / `portrait_costume_design_id` | 否 | 头像服装/至臻设计（需存在于静态表） |
| `top_percent` | 否 | Colosseum 展示百分比 |
| `bless_id` | 否 | Colosseum 祝福 ID 数组 |
| `match` | 是 | 匹配规则，见下 |
| `lineups` | 是 | 至少 1 套阵容，见下 |

`match` 字段：

```json
{
  "modes": ["pvp", "colosseum"],
  "vp_min": 0,
  "vp_max": 1150,
  "weight": 10,
  "preferred_for": [],
  "preferred": false
}
```

- `modes`：该对手出现的模式；
- `vp_min` / `vp_max`：调用者当前 VP 的分数段（`null` 表示不限）；
- `weight`：加权随机权重；
- `preferred_for`：调用者 OwnerIndex 列表，命中时优先；
- `preferred`：全局首选标记；多个候选人按“首选 > 分数段 > 权重/轮换”决策。

### 3.3 阵容与角色

```json
"lineups": [
  {
    "weight": 1,
    "characters": [
      {
        "char_id": 6470,
        "costume_id": 64701,
        "level": 5,
        "equips": [{"equip_id": 10010, "level": 3}]
      }
    ]
  }
]
```

- `characters`：角色引用必须存在于静态角色表；`costume_id` 必须是该角色的有效服装；`level` 受角色等级上限约束；缺省服装由 gamedata 校验/补全；
- 角色条目可选字段：`awake`（觉醒列表，元素结构以 `pvp_bots.py` 校验与协议 schema 为准）、`main_options` / `sub_options` 等可透传给游戏快照的扩展字段（未知/非法会被校验拒绝）；
- `equips[]`：`equip_id`、`level`；可选 `main_options` / `sub_options`（形如 `[{"GroupId": int, "Id": int}]`），省略时由 gamedata 按确定性规则补全合法默认词条；
- 服务端为每个角色/服装/装备生成自洽的合成 InvenIndex，保证客户端解码与引用关系合法；客户端收到的 `EnemyDeckInfo`、`EnemyCharInfo`、`EnemyCostumeInfo`、`EnemyEquipInfo`、`EnemyBuffStatInfo`、`EnemyAwakeInfo` 等均来自同一快照。

### 3.4 自定义文件示例

```json
{
  "schema_version": 1,
  "matchmaking": {
    "pvp": {"source": "bots_first"},
    "colosseum": {"source": "bots_first"}
  },
  "bots": [
    {
      "id": "my_rival",
      "name": "我的宿敌",
      "owner_index": 99001234,
      "user_id": "Bot_MyRival",
      "vp": 1400,
      "rank": 6,
      "enemy_exp": 700,
      "portrait_costume_id": 64701,
      "portrait_costume_design_id": 0,
      "match": {
        "modes": ["pvp", "colosseum"],
        "vp_min": 0,
        "vp_max": null,
        "weight": 1.0,
        "preferred_for": [],
        "preferred": false
      },
      "lineups": [
        {
          "weight": 1,
          "characters": [
            {"char_id": 6470, "costume_id": 64701, "level": 10},
            {"char_id": 6480, "costume_id": 64801, "level": 10},
            {"char_id": 6490, "costume_id": 64901, "level": 10},
            {"char_id": 6500, "costume_id": 65001, "level": 10},
            {"char_id": 6010, "costume_id": 60101, "level": 10}
          ]
        }
      ]
    }
  ]
}
```

> 上述角色/服装/装备 ID 仅为示例；请使用你客户端版本静态表中真实存在的 ID（可从 `analysis/export/common` 查看，或直接基于默认配置中的 4 名示例对手修改）。

## 4. 使用环境变量指定自定义配置

```powershell
$env:BD2_PVP_BOTS_CONFIG = "C:\BD2LocalSuite\my_pvp_bots.json"
powershell -File scripts\pvp-bots.ps1 validate
powershell -File scripts\pvp-bots.ps1 list
powershell -File scripts\pvp-bots.ps1 match --mode pvp --vp 1000 --seed 42
```

生效顺序：CLI `--config` > `BD2_PVP_BOTS_CONFIG` > `server/config/pvp_bots.json` > 内置安全默认（1 个示例对手）。

## 5. 只读 CLI

```powershell
# 校验配置结构 + gamedata 引用；非法时退出码 1 并逐条给出 JSON 路径与原因
python server\tools\pvp_bots_cli.py validate

# 查看当前生效对手、匹配来源、权重/VP 段/阵容摘要
python server\tools\pvp_bots_cli.py list

# 预览一次确定性选人（不写库；相同 seed + 配置 -> 相同结果）
python server\tools\pvp_bots_cli.py match --mode pvp --vp 1000 --seed 42
python server\tools\pvp_bots_cli.py match --mode colosseum --vp 2100 --seed 42 --json
```

## 6. 回退与容错

- 配置 JSON 损坏、字段非法或引用的角色/服装/装备不存在：校验失败；服务端加载时会打印明确错误并回退内置安全默认对手（`Bot_FallbackRookie`，owner 99000101），接口保持可用；
- 热加载失败不会破坏上一份可用配置（完整保存文件后自动恢复）；
- 对手构建异常时按匹配来源回退真实玩家/旧 AI 镜像，不会让 PvP/Colosseum 匹配接口报错；
- 真实玩家回退路径保留原逻辑：仍按原有规则结算/扣减防守方 VP 与历史。

## 7. 测试与限制

自动化测试（Release 内置 Python）：

```powershell
Push-Location server
..\runtime\python\python.exe -X utf8 -m unittest tests.unit.test_pvp_bots tests.integration.test_pvp_bots -v
Pop-Location
```

覆盖：默认/自定义/非法配置、确定性与权重/轮换/首选选择、配置来源切换（`bots_first`/`auto`/`bots_only`/`players_only`）、PvP 匹配完整字段、PvP 开战/结算/历史/重复结算拒绝、Colosseum 匹配/结算/历史、真实玩家回退。

限制：

- PvP 结果信任客户端，不防作弊；脚本对手不进入排行榜，`rank` 仅为展示；
- Colosseum 协议本身不向匹配响应下发对手装备/段位，装备只保留在服务端回放快照；PvP 响应包含完整装备；
- 默认 `buff_stats: "caller"` 继承调用者增益；写成显式数组时请确保与目标版本属性枚举一致；
- 极端同大小同 mtime 的配置改写可能不触发热加载，保存完整文件或重启服务端即可；
- 未在所有客户端版本/装备组合上穷举渲染效果；升级官方版本后需先更新静态表与兼容性基线。
