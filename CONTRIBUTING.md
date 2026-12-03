# 參與貢獻與提供回饋（Contributing）

感謝你關注 **Bonsai 2.5 M6 Fusion**！無論是實測回饋、抓 Bug、優化早停策略，或新增其他領域的 Playbook 與靜態驗證器，都非常歡迎。

## 回饋方式
1. **體驗與跑分回饋**：請使用 [Benchmark / 回饋模板](.github/ISSUE_TEMPLATE/feedback.md) 開立 Issue，附上模型版本、硬體配置、測試場景與觀察結果。
2. **回報問題**：請使用 [Bug 回報模板](.github/ISSUE_TEMPLATE/bug_report.md) 附上重現步驟與相關日誌（**請務必去除任何個人金鑰或路徑**）。
3. **提交 PR**：
   - Fork 本專案並建立獨立分支。
   - 若修改 `gateway/m6_fusion_gateway.py`，請確認通過 `python -m py_compile gateway/m6_fusion_gateway.py` 與 `gateway/test_m6_gateway_e2e.py`。
   - 嚴禁提交任何 API Key、個人憑證、模型權重檔或未去敏的私人資料。
