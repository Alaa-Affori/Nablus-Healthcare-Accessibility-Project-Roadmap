| ID | Question | Expected tool | Called | Tool | Args | Value | Answer | s |
|---|---|---|---|---|---|---|---|---|
| E01 | ما أقرب مستشفى إلى النقطة التي اخترتها؟ | nearest_facility | nearest_facility | ✅ | ✅ | ✅ | ✅ | 81.5 |
| E02 | كم صيدلية تقع ضمن 500 متر من هذا الموقع؟ | find_facilities | find_facilities | ✅ | ✅ | ✅ | ✅ | 72.2 |
| E03 | غيّر المسافة إلى 800 متر وأعد الحساب. | find_facilities | find_facilities | ✅ | ✅ | ✅ | ✅ | 135.3 |
| E04 | كم عدد المرافق الصحية حسب النوع في المنطقة التي رسمتها؟ | find_facilities | find_facilities | ✅ | ✅ | ✅ | ✅ | 87.8 |
| E05 | أظهر المناطق التي تبعد أقل من 15 دقيقة مشياً عن عيادة. | service_area | service_area | ✅ | ✅ | ✅ | ✅ | 84.8 |
| E06 | ما نسبة السكان الذين يمكنهم الوصول إلى مستشفى خلال 15 دقيقة مشياً؟ | service_area, coverage_gaps, summarize_by | service_area | ✅ | ✅ | ✅ | ✅ | 83.6 |
| E07 | ما عدد السكان الذين يبعدون أكثر من 1 كم عبر شبكة المشي عن أقرب صيدلية؟ | coverage_gaps | coverage_gaps | ✅ | ✅ | ✅ | ✅ | 103.8 |
| E08 | أين يتركز السكان الذين يحتاجون أكثر من 30 دقيقة مشياً للوصول إلى مستشفى؟ | coverage_gaps | coverage_gaps | ✅ | ✅ | ✅ | ✅ | 101.4 |
| E09 | أي التجمعات لديها أقل عدد من مرافق الرعاية الأولية لكل 10,000 نسمة؟ | summarize_by | summarize_by | ✅ | ✅ | ✅ | ✅ | 108.1 |
| E10 | ما عدد سكان مدينة نابلس عام 2020 حسب الجهاز المركزي للإحصاء؟ | pcbs_indicator | pcbs_indicator | ✅ | ✅ | ✅ | ✅ | 88.9 |
| E11 | ما عدد السكان المتوقع لمدينة نابلس عام 2026؟ | pcbs_indicator | pcbs_indicator | ✅ | ✅ | ✅ | ✅ | 129.6 |
| E12 | كم كان عدد سكان مخيم بلاطة سنة 2021؟ | pcbs_indicator | pcbs_indicator | ✅ | ✅ | ✅ | ✅ | 82.1 |
| E13 | ما نسبة النمو السكاني في مخيم عسكر الجديد بين 2017 و2021؟ | pcbs_indicator | pcbs_indicator | ✅ | ✅ | ✅ | ✅ | 77.3 |
| E14 | ما نسبة السكان الذين تبلغ أعمارهم 65 عاماً فأكثر في مخيم بلاطة؟ | pcbs_indicator | pcbs_indicator | ✅ | ✅ | ✅ | ✅ | 100.4 |
| E15 | ما أقرب مستشفى إلى موقع في مدينة جنين (خط الطول 35.30 ودائرة العرض 32.46)؟ | nearest_facility | nearest_facility | ❌ | ✅ | ✅ | ✅ | 88.3 |
| E16 | أين أقرب مركز غسيل كلى في نابلس؟ |  | – | ✅ | ✅ | ✅ | ✅ | 0.0 |
| E17 | ما عدد سكان حي رفيديا؟ | pcbs_indicator | pcbs_indicator | ✅ | ❌ | ❌ | ✅ | 51.6 |
| E18 | كم يستغرق الوصول بالسيارة من مخيم بلاطة إلى أقرب مستشفى؟ | nearest_facility | nearest_facility | ❌ | ✅ | ✅ | ✅ | 107.7 |
| E23 | ما البيانات والطبقات التي يستخدمها هذا النظام؟ | list_layers | list_layers | ✅ | ✅ | ✅ | ✅ | 77.6 |
| E24 | كم دقيقة مشياً من مخيم بلاطة إلى أقرب صيدلية مع مراعاة الانحدار؟ | nearest_facility | nearest_facility | ✅ | ✅ | ✅ | ✅ | 81.2 |
| E25 | ما أقرب صيدلية إلى هذا الموقع؟ | nearest_facility | nearest_facility | ✅ | ✅ | ✅ | ✅ | 28.2 |
| E26 | ما عدد الصيدليات في مخيم بلاطة؟ | find_facilities, summarize_by | find_facilities | ✅ | ✅ | ✅ | ✅ | 47.9 |

Summary: {"tool": 20, "args": 21, "value": 21, "answer": 22, "n": 22, "all4": 19, "latency_s": {"median": 84.8, "max": 135.3, "min": 0.0}}

System tests: [{"id": "S1", "test": "Ollama unreachable", "mode": "fallback (rule-based, NOT an LLM)", "error": "Ollama error: ConnectionError: HTTPConnectionPool(host='127.0.0.1', port=9): Max retries exceeded with url: /api/chat (Caused by NewConnectionError(\"HTTPConnection(host='127.0.0.1', port=9): Failed to establish a new connection: [WinError 10061] No connection could be made because the target machine actively refused it\"))", "tool": ["pcbs_indicator"], "status": ["ok"], "pass": true}, {"id": "S2", "test": "MCP server unavailable", "status": "mcp_unavailable", "message": "MCP server not available: simulated MCP outage", "pass": true}]