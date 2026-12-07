# 余厚留痕 · 隧道衬砌热湿教学台

`lining_lab` 是 Python 3.11+ 标准库和 SQLite 实现的离散教学模型。所有量值属于虚构封闭台架。适用于逐拍查看腔内能量分账、两层库存、剩余厚度、锚件分载和维修世代。

## 从仓库根运行

```sh
scratch=$(mktemp -d)
python3 -B -m lining_lab --help
python3 -B -m lining_lab --db "$scratch/lab.sqlite" init
python3 -B -m lining_lab --db "$scratch/lab.sqlite" demo
python3 -B -m lining_lab --db "$scratch/lab.sqlite" show --scene joint-closed
python3 -B -m lining_lab --db "$scratch/lab.sqlite" audit --scene joint-failed
python3 -B -m lining_lab.recheck
python3 -B -m unittest discover -s tests -v
```

`init --seed FILE` 建一个场景。无 `--seed` 时只建立数据库。相同 ID 和规范种子重投返回原建场回执。`demo` 使用 [公开夹具](fixtures/acceptance.json) 在同库创建 13 个隔离场景，可以重跑。`show` 提供当前及历史世代、事件、同拍各轮和守恒账。`audit` 以只读连接取得原库一致快照，在临时数据库重放并核对。`recheck` 独立以有理数计算公开夹具，可以用 `--fixtures FILE` 指定夹具，其差异包含场景、拍和字段。

### 自建场景

```sh
cat > "$scratch/seed.json" <<'JSON'
{"scene":"classroom","mode":"joint","rule_version":1,"seed":{"front":{"u":0,"l":0},"back":{"u":0,"l":0},"anchors":{"A":8,"B":8}}}
JSON
cat > "$scratch/shot.json" <<'JSON'
{"scene":"classroom","key":"shot-1","expected_version":0,"expected_tick":0,"e":8,"f":"1/2","vent":false}
JSON
python3 -B -m lining_lab --db "$scratch/lab.sqlite" init --seed "$scratch/seed.json"
python3 -B -m lining_lab --db "$scratch/lab.sqlite" tick --input "$scratch/shot.json"
```

种子顶层为 `scene`、`mode`、`rule_version`、`seed`。规则版本为整数 `1`。`joint` 使用 `front,back,anchors`，`lining` 使用 `front,back`，`anchor` 使用 `anchors`，`radiation` 使用 `{}`。每层仅填 `u`（0–32 J）和 `l`（0–8 g），初始厚 2 cm、蒸汽零。`anchors` 必须恰含 `A,B`，初装均在役。独立锚板温升初始为零，投影厚 2 cm。闭区间含端点。

全部业务命令读取 UTF-8 `--input FILE`，共同字段为 `scene,key,expected_version,expected_tick`。场景和键为 1–48 位 ASCII 字母、数字、下划线或连字符。版本和拍号是非负 JSON 整数，同从零开始。业务提交加一个版本，每个 `tick` 加一拍（1 教学秒）。每场景最多 256 个提交。

| 命令 | 适用模式 | 附加字段 |
| --- | --- | --- |
| `tick` | `joint` | `e` 0–8 J，`f` 为 0、1/2 或 1，`vent` 布尔值 |
| `radiation tick` | `radiation` | `e,f` 同上，`h` 为 1 或 2 cm，`u` 为拍首显热 0–64 J |
| `lining tick` | `lining` | `q,r` 分别为外给吸收和退热（J），`vent` 布尔值 |
| `anchor tick` | `anchor` | `theta_front,theta_back` 各 0–32 K，`chip` 布尔值 |
| `lining replace` | `joint`, `lining` | 无 |
| `anchor replace` | `joint`, `anchor` | `slot` 为 `A` 或 `B`，`capacity` 为 1/4–8 N |
| `reset` | `joint`, `lining`, `anchor` | 无 |

物理值输入为 JSON 整数或 `"p/q"`，分母为正，分子及分母绝对值各不超过 1000000。JSON 布尔值仅用于开关或信号。小数、非有限值、重复键、缺失键和多余键均拒绝。持久化物理值用约分字符串，整数省去分母。蒸发、凝结分录中的数组次序为前层、后层，传热和蒸汽迁移正号表示前到后。回执附 `units`。

## 相位、单位和状态

1. **入射**。拍首厚度给容量 `C=2hF` J，`I=E·f`，`Q=min(I,C)`。旁路 `E−I`、返腔 `I−Q` 各自进入封闭汇。首拍前为 `UNSAMPLED`，仅溢散大于零为 `SATURATED`，其余为 `CLEAR`。
2. **退热**。拍首温升 `θ=U/(2h)` K，`R=min(UF,θF)` J 进入冷汇。前层显热变为 `UF+Q−R`。独立衬砌允许 `0≤Q≤C` 和 `0≤R≤min(UF,θF)`。
3. **导热**。交换后温升给有向传热 `D=(θF−θB)/(hF+hB)` J，前减后加。厚度为拍首之值。
4. **两相迁移**。各层蒸发 `ev=min(L,U/2,max(0,θ−1))` g，扣去液水与 `2ev` J，增记蒸汽。两层蒸发完成后迁移 `M=(VF/hF−VB/hB)/2` g，前减后加，潜热为 `2M` J。开孔排出前层 `min(1,VF)` g，闭孔为零。凝结前温升 `≤1 K` 时一次性凝结该层全部剩余蒸汽并将潜热转回显热。
5. **剥落**。凝结后孔压 `P=2VF/hF` kPa。完整前层达到 `3/4` kPa 即剥去 1 cm 和各一半库存，`FULL` 转 `THIN`，世代保留。厚度更新立即用于拍末温升和连接，下拍起用于换热。薄层达到同阈值时保留本拍库存，锁存 `REPEAT_PRESSURE`。
6. **分载**。剥落先使在役浅锚 A 转 `DETACHED`。板需求 `T=2·abs(θF−θB)` N，由本轮 `ACTIVE` 锚等分。超过容量的锚同轮转 `BROKEN`，幸存者继续均分原需求。容量等号通过。空集合锁存 `NO_ANCHOR`，含零需求的情况。
7. **冷态维修**。任何锁存使 `READY` 转 `HOLD`。联合台仅接受 E 为零的冷却拍，衬砌台仅接受 Q 为零的拍。独立锚台在锁存期间可继续提交 `chip=false` 的观测，薄层再次给出 `chip=true` 会拒绝。维修和复位要求两层当前温升均不超过 1 K，含衬砌场景还要求两层蒸汽为零。换板仅限薄前层，拆卸库存入账，新世代厚 2 cm、三项库存归零。换锚仅限已断或脱离的槽，A 须装在完整前层上。`reset` 在 `HOLD` 时核查再超压前层已换、适用场景有在役锚且当前等分通过，随后清锁并引用层和锚世代。独立锚台薄层允许更换 B 和复位。
8. **守恒与重放**。每拍辐射满足 `E=旁路+返腔+Q`。每次衬砌或联合提交核算初始水＝当前水＋排汽＋碎片＋拆卸，以及初始显热和潜热加供热＝当前显热和潜热加各汇能量。潜热为 `2V` J。联合供热记 E，衬砌独立台记 Q。SQLite 启用外键、WAL 和 5 秒忙等待。写事务以 `BEGIN IMMEDIATE` 原子保存当前实体、事件与分录。同键同规范请求及命令返回原回执，异文触发冲突。新键须匹配当前版本和拍号。

## 输出和错误码

业务输出一个 JSON 对象，已入账的饱和、剥落、超压和锚件断裂与成功写入统一返回退出码 `0`。回执包含 `scene,version,tick,state,locks,event,entries,reasons,units`。错误包含 `code,blockers` 及能取得的当前版本。退出码 `2` 对应以下输入、冲突、前置或差异，退出码 `3` 对应 `STORAGE_ERROR`（含守恒失败导致的回滚）。

| 错误码 | 含义 |
| --- | --- |
| `INVALID_INPUT` | CLI、JSON 或字段值不合法 |
| `UNKNOWN_MODE`, `UNKNOWN_RULE_VERSION`, `UNKNOWN_SCHEMA_VERSION` | 不支持的台架模式、规则版或数据库模式版 |
| `UNKNOWN_SCENE`, `SEED_CONFLICT`, `MODE_MISMATCH` | 场景缺失、种子冲突或命令与模式不符 |
| `KEY_CONFLICT`, `STALE`, `LIMIT` | 同键异文、期望版本或拍号不符、提交达上限 |
| `BOUNDARY`, `HOLD`, `NOT_COLD`, `PRECONDITION` | 边界矛盾、锁存限制、未到冷态或维修条件未满足 |
| `AUDIT_DIFFERENCE` | 原库与重放不同，报告可定位的版本、实体和字段 |

## 首版范围

1. 辐射互照。首版只有合成开口、单受热面与独立冷汇。
2. 多层界面。首版固定前后两层，以总厚为导热阻力代理。
3. 可逆吸附。首版水只有自由液态和蒸汽两项库存。
4. 背部渗补。首版无外部水源，初始水仅在两层与各汇之间转移。
5. 分区防剥连接。首版单板两锚，无跨板分载。
6. 循环疲劳。首版逐拍静态容量裁定，断裂外无累积容量衰减。
7. 碎片二次接触。首版碎片离开后只留出账，不参与后续热交换和受力。
8. 可退化排汽。首版排汽口只区分开闭，打开后的限额固定。

此台架用于合成边界下的教学核算。输入和结果的适用范围是本地模型与模拟台架。
