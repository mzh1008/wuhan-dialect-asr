# 归档：已放弃路线与中间实验

这里的文档**不是废纸**，而是"我们试过什么、为什么放弃"的记录。
放进 archive 只是为了让验收组先看到结论，需要追溯时再来翻。

## 已放弃的路线（结论已写入正式报告）

| 路线 | 为什么放弃 | 关键证据 |
|---|---|---|
| **帧级对齐（CTC / MFA）** | 三轮指标全不达标（首轮 G2 PCO 0.667、G3 27.6%、G4 19.5%） | `ctc_align_test.md` `ctc_g1_split_audit.md` `ctc_pipeline_20261127.md` `ctc_train_result_20261127.md` |
| **逐音节实测调值** | 标注两字组表 top1 中位仅 9%、留一说话人 6.7% | `tone_feasibility_20261127.md` `tone_analysis.md` `tone_contour_decision.md` |
| **调值填充的几种变体** | 最终定为规则口径 fixed-v1（见 `reports/final_tone_fixed_v1.md`） | `tone_fill_strategy_20261127.md` |

## 中间实验（被后续版本取代）

| 文件 | 说明 | 现行结论 |
|---|---|---|
| `ipa_v1_result.md` `ipa_retrain_20261126.md` `ipa_1ep_b_oldweights_newref.md` | IPA LoRA 的 1 epoch / 早期版本 | 采用 3 epoch：**76.08%**（`reports/ipa_3ep_c_result.md`） |
| `ipa_spec_v2_diff.md` `ipa_spec_v2_impact.md` `v2_red_rows.md` `a0_a3_ipa_v2_pipeline.md` | 记音规范 v2 的调整过程与影响面 | 四项约定已定案（`reports/定案_20261126_四项记音.md`） |

## 一句话

正式结论只看这几份：
`reports/web_acceptance.md`（验收）· `reports/ipa_3ep_c_result.md`（IPA 指标）·
`reports/local_backend_check.md`（工程实测）· `reports/final_tone_fixed_v1.md`（调值口径）·
`reports/定案_20261126_四项记音.md`（记音规范）。
