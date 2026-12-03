# IPA 音节级评测（test）

- 评测句数 **591** / 参考句数 591
- 参考音节数 **6053**

| 口径 | 音节准确率 | 句级完全一致 |
|---|---|---|
| **折叠后**（听得对不对） | **74.16%** | 7.45% |
| 严格一致（符号写得对不对） | 74.10% | 7.45% |
| 变体容忍（+ 多合法变体） | 80.62% | 7.45% |

- 音节 PER（错/替/漏/多）= **26.68%**（替换 1523、漏读 45、多读 47）

## 错误样例（前 10）

| utt | 参考 | 预测 |
|---|---|---|
| G0580_1_S0001.wav | `pɤ tɕin ti tɕiou ɕy sɿ tsʰaŋ tsai laɚ` | `pɤ tɕin ti tɕiou ɕy sɿ tsʰaŋ tsɛ la a` |
| G0580_1_S0002.wav | `tsɤu tsuaŋ sɿ lei ti sən i tsai la li la xo` | `tso tsoŋ sɿ lɛi ti sən i tsai la li la xo` |
| G0580_1_S0003.wav | `pin ɕin li tʰou ɕy ɕyn tsɿ laɚ` | `pʰin ɕin i tʰou ɕy ɕyɛn tsɿ la a` |
| G0580_1_S0005.wav | `yn lan iou kʰa fei pʰei ɕyn tɕi ti ma` | `yŋ lan iou kʰa fei pʰei ɕyn tɕi ti ma` |
| G0580_1_S0008.wav | `pɤ tai fu tɕʰy pan ɕiau ko tsɿ mu iaŋ` | `pɤ tai fu ɕy pan ɕiau ko tsɤ mo iaŋ` |
| G0580_1_S0010.wav | `la li iou miɛn fei li sou tɕi iou ɕi ɕia tsai` | `la li iou miɛn fei ti sou tɕi iou ɕi ɕia tsai` |
| G0580_1_S0011.wav | `i loŋ in pʰaŋ uei xo tʰu lan tou pu tau` | `i toŋ in pʰaŋ uei xɤ tʰu lan tou pu tau` |
| G0580_1_S0012.wav | `tsʰɿ xɤ tsʰo n tsɤ ma xuan suan tsʰəŋ ko tɕi taŋ uei mi` | `tsʰɿ xɤ tsʰun tsən mo xuan suan tsʰən ko tɕi taŋ uei mi` |
| G0580_1_S0013.wav | `tsʰən tso xo tsʰɤ lən pu lən tai tsʰai tau` | `tsʰən tso xo tsʰɤ lən pu lən tai tsʰɛi tau` |
| G0580_1_S0014.wav | `mu tɕʰin sən lɿ soŋ sən mɤu li u xaŋ` | `mu tɕʰin sən lɿ soŋ sən mo li u xa` |
