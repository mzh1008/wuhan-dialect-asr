import json
# 读取
with open('G0006_1_S0301.json', 'r', encoding='utf-8') as f:
    data = json.load(f)
# 导出（ensure_ascii=False 是关键）
with open('G0006_1_S0301_fixed.json', 'w', encoding='utf-8') as f:
    json.dump(data, f, ensure_ascii=False, indent=2)