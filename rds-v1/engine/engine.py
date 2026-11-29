#!/usr/bin/env python3
"""RDS 第一版適應性問卷引擎（規則選題，不使用模型）。

優先度 = 欄位影響力 × 不確定度 ÷ 填答成本
用法： python3 engine/engine.py cases/zhang.json
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_OPTIONAL = 15      # 非必問題的上限
MIN_PRIORITY = 1.0     # 低於此值就不值得問
CONFIRMED = 0.8        # 信心度達此值視為已確定
SKIP, UNKNOWN = "__skip__", "__unknown__"


def load(name):
    return json.loads((ROOT / "spec" / name).read_text(encoding="utf-8"))


class Engine:
    def __init__(self):
        self.fields = {f["id"]: f for f in load("fields.json")["fields"]}
        self.questions = load("questions.json")["questions"]
        self.chapters = load("chapters.json")["chapters"]
        self.state = {}      # field -> {value, conf, source, status}
        self.asked = []

    # ---- 狀態 ----
    def set(self, field, value, conf, source, status="known"):
        self.state[field] = {"value": value, "conf": conf, "source": source, "status": status}

    def uncertainty(self, field):
        s = self.state.get(field)
        if s is None:
            return 1.0
        if s["status"] in ("survey", "declined"):
            return 0.0           # 已轉現勘或屋主跳過，不再追問
        return 0.0 if s["conf"] >= CONFIRMED else 1.0 - s["conf"]

    def has_value(self, field):
        s = self.state.get(field)
        return bool(s) and s["status"] == "known"

    def confirmed(self, field):
        return self.has_value(field) and self.state[field]["conf"] >= CONFIRMED

    # ---- 選題 ----
    def triggered(self, q):
        t = q.get("trigger")
        if not t:
            return True
        if not self.confirmed(t["field"]):   # 判讀出來但還沒確認的值，不拿來觸發追問
            return False
        v = self.state[t["field"]]["value"]
        if "known" in t:
            return True
        if "in" in t:
            return v in t["in"]
        if "contains_any" in t:
            return any(x in (v if isinstance(v, list) else [v]) for x in t["contains_any"])
        return False

    def priority(self, q):
        f = self.fields[q["fills"]]
        return f["impact"] * self.uncertainty(q["fills"]) / q["cost"]

    def next_question(self):
        optional_asked = sum(1 for q in self.asked if not q.get("mandatory"))
        best, best_p = None, -1.0
        for q in self.questions:
            if q in self.asked or q.get("always_last") or not self.triggered(q):
                continue
            if self.uncertainty(q["fills"]) == 0:
                continue
            p = self.priority(q)
            if q.get("mandatory"):
                pass                           # 安全必問題不受題數上限與門檻限制
            elif optional_asked >= MAX_OPTIONAL or p < MIN_PRIORITY:
                continue
            if p > best_p:
                best, best_p = q, p
        return best, best_p

    def answer(self, q, value):
        self.asked.append(q)
        if value == SKIP:
            self.set(q["fills"], None, 0, "q", "declined")
        elif value == UNKNOWN:
            self.set(q["fills"], None, 0, "q", "survey")
        else:
            self.set(q["fills"], value, 1.0, "q")

    # ---- 輸出 ----
    def chapter_status(self):
        out = []
        for c in self.chapters:
            missing = [self.fields[f]["label"] for f in c["requires"] if not self.has_value(f)]
            out.append((c, missing))
        return out

    def survey_list(self):
        items = [f["label"] for f in self.fields.values() if f["impact"] == 0]
        items += [self.fields[k]["label"] for k, s in self.state.items() if s["status"] == "survey"]
        return items

    def to_confirm(self):
        return [(self.fields[k]["label"], s["value"]) for k, s in self.state.items()
                if s["status"] == "known" and s["source"] != "q"]


def simulate(case_path):
    case = json.loads(Path(case_path).read_text(encoding="utf-8"))
    e = Engine()
    for field, x in case.get("extracted", {}).items():
        e.set(field, x["value"], x["conf"], x["source"])
    print(f"【文件與照片判讀】先填入 {len(case.get('extracted', {}))} 個欄位\n")

    print("【問卷過程】")
    while True:
        q, p = e.next_question()
        if q is None:
            break
        if q["id"] not in case["answers"]:
            raise SystemExit(f"案例缺少 {q['id']} 的答案：{q['text']}")
        a = case["answers"][q["id"]]
        e.answer(q, a)
        tag = "必問" if q.get("mandatory") else f"{p:.1f}"
        shown = {SKIP: "（先跳過）", UNKNOWN: "（不知道 → 轉現勘）"}.get(a, a) if isinstance(a, str) else "、".join(a)
        print(f"{len(e.asked):>2}. [{q['id']}｜{tag}] {q['text']}\n      → {shown}")
    last = next(q for q in e.questions if q.get("always_last"))
    if last["id"] in case["answers"]:
        e.answer(last, case["answers"][last["id"]])
        print(f"{len(e.asked):>2}. [{last['id']}｜結尾開放題] {last['text']}\n      → {case['answers'][last['id']]}")

    total = len(e.questions)
    print(f"\n【結果】問了 {len(e.asked)} 題／題庫共 {total} 題，跳過 {total - len(e.asked)} 題")
    not_asked = [q["id"] for q in e.questions if q not in e.asked]
    print("未出現的題目：" + "、".join(not_asked))

    print("\n【各章可否產出】")
    for c, missing in e.chapter_status():
        if missing:
            print(f"第 {c['id']} 章 {c['title']}：降級（缺：{'、'.join(missing)}）\n      寫法：{c['degrade']}")
        else:
            print(f"第 {c['id']} 章 {c['title']}：完整")

    print("\n【確認頁：請屋主確認 AI 判讀的內容】")
    for label, value in e.to_confirm():
        print(f"- {label}：{value}")

    print("\n【直接列入現勘檢查表】")
    for item in e.survey_list():
        print(f"- {item}")


if __name__ == "__main__":
    simulate(sys.argv[1] if len(sys.argv) > 1 else ROOT / "cases" / "zhang.json")
