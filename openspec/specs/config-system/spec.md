# Config System Specification

## Purpose

用声明式 YAML 描述池子、规则、成本与组合四类对象，并在加载时校验字段，使新增池子、规则或组合只需改配置、无需改代码。

## Requirements

### Requirement: 四类声明式配置
系统 SHALL 从 `config/` 读取四类 YAML：`pools/*.yaml`（池成员规则）、`rules/*.yaml`（因子、方向、筛选、中性化、成本名、持仓数等）、`costs/*.yaml`（交易成本档案）、`portfolios.yaml`（组合实例清单）。

#### Scenario: 新增一个组合
- **WHEN** 在组合清单追加一行并指定池、规则、资金、起始日
- **THEN** 日常编排自动包含该组合，无需修改引擎代码

### Requirement: 配置加载严格校验
系统 SHALL 拒绝未知键：顶层字段、规则内的筛选键与中性化键、池的 universe 与 filters 键均在白名单内校验，出现未知键 MUST 抛出带路径与合法键列表的错误，不得静默忽略。

#### Scenario: YAML 键名拼写错误
- **WHEN** 规则文件写成 `rebalence` 或 filters 中出现未支持键
- **THEN** 加载配置时报错并指明未知键，不产生默认行为

### Requirement: 规则生命周期状态
系统 SHALL 为每条规则维护状态字段（提议、测试、已验证、已否决、模拟盘、退役），被否决或退役的规则 MUST 保留存档但不得被活跃组合引用。

#### Scenario: 规则退役
- **WHEN** 某规则被标记为退役并注释掉对应组合
- **THEN** 该规则配置与历史产物保留，日常编排不再运行它

### Requirement: 组合级覆盖
系统 SHALL 支持组合级覆盖持仓数、调仓频率与兼容基础规则，覆盖仅作用于执行层，规则文件中的研究规格保持不变。

#### Scenario: 组合覆盖调仓频率
- **WHEN** 组合配置指定月度而规则为季度
- **THEN** 该组合按月度判定窗口，规则文件中的季度设定不变
