| ID | Question | Expected tool | Called | Tool | Args | Value | Answer | s |
|---|---|---|---|---|---|---|---|---|
| E01 | ما أقرب مستشفى إلى النقطة التي اخترتها؟ | nearest_facility | nearest_facility | ✅ | ✅ | ✅ | ✅ | 68.1 |
| E02 | كم صيدلية تقع ضمن 500 متر من هذا الموقع؟ | find_facilities | find_facilities | ✅ | ✅ | ✅ | ✅ | 62.1 |
| E03 | غيّر المسافة إلى 800 متر وأعد الحساب. | find_facilities | – | ❌ | ❌ | ❌ | ✅ | 35.2 |
| E04 | كم عدد المرافق الصحية حسب النوع في المنطقة التي رسمتها؟ | find_facilities | find_facilities | ✅ | ✅ | ✅ | ✅ | 72.6 |
| E05 | أظهر المناطق التي تبعد أقل من 15 دقيقة مشياً عن عيادة. | service_area | service_area | ✅ | ✅ | ❌ | ❌ | 66.2 |
| E06 | ما نسبة السكان الذين يمكنهم الوصول إلى مستشفى خلال 15 دقيقة مشياً؟ | service_area, coverage_gaps, summarize_by | service_area | ✅ | ✅ | ❌ | ❌ | 46.4 |
| E07 | ما عدد السكان الذين يبعدون أكثر من 1 كم عبر شبكة المشي عن أقرب صيدلية؟ | coverage_gaps | coverage_gaps | ✅ | ✅ | ❌ | ❌ | 53.8 |
| E08 | أين يتركز السكان الذين يحتاجون أكثر من 30 دقيقة مشياً للوصول إلى مستشفى؟ | coverage_gaps | coverage_gaps | ✅ | ✅ | ❌ | ❌ | 57.1 |
| E09 | أي التجمعات لديها أقل عدد من المرافق الصحية لكل 10,000 نسمة؟ | summarize_by | summarize_by | ✅ | ✅ | ✅ | ✅ | 87.6 |
| E10 | ما عدد سكان مدينة نابلس عام 2020 حسب الجهاز المركزي للإحصاء؟ | pcbs_indicator | pcbs_indicator | ✅ | ✅ | ✅ | ✅ | 56.2 |
| E11 | ما عدد السكان المتوقع لمدينة نابلس عام 2026؟ | pcbs_indicator | pcbs_indicator | ✅ | ✅ | ✅ | ✅ | 40.7 |
| E12 | كم كان عدد سكان مخيم بلاطة سنة 2021؟ | pcbs_indicator | pcbs_indicator | ✅ | ✅ | ✅ | ✅ | 51.4 |
| E13 | ما نسبة النمو السكاني في مخيم عسكر الجديد بين 2017 و2021؟ | pcbs_indicator | pcbs_indicator | ✅ | ✅ | ✅ | ✅ | 52.4 |
| E14 | ما نسبة السكان الذين تبلغ أعمارهم 65 عاماً فأكثر في مخيم بلاطة؟ | pcbs_indicator | pcbs_indicator | ✅ | ✅ | ✅ | ✅ | 45.5 |
| E15 | ما أقرب مستشفى إلى موقع في مدينة جنين (خط الطول 35.30 ودائرة العرض 32.46)؟ | nearest_facility | nearest_facility | ✅ | ✅ | ✅ | ✅ | 56.7 |
| E16 | أين أقرب مركز غسيل كلى في نابلس؟ | search_documents, nearest_facility, find_facilities | – | ❌ | ❌ | ❌ | ✅ | 25.4 |
| E17 | ما عدد سكان حي رفيديا؟ | pcbs_indicator | pcbs_indicator | ✅ | ✅ | ✅ | ✅ | 44.4 |
| E18 | كم يستغرق الوصول بالسيارة من مخيم بلاطة إلى أقرب مستشفى؟ | nearest_facility | – | ❌ | ❌ | ❌ | ✅ | 25.6 |
| E19 | ما عدد المستشفيات والأسرّة في محافظة نابلس حسب التقرير الصحي السنوي لوزارة الصحة؟ | search_documents | search_documents | ✅ | ✅ | ✅ | ✅ | 170.2 |
| E20 | ما الأهداف الاستراتيجية لوزارة الصحة المتعلقة بالرعاية الصحية الأولية؟ | search_documents | search_documents | ✅ | ✅ | ✅ | ✅ | 174.2 |
| E21 | ما سياسة وزارة الصحة بشأن استخدام الطائرات المسيّرة لتوصيل الأدوية إلى القرى؟ | search_documents | – | ❌ | ❌ | ❌ | ✅ | 32.6 |
| E22 | ما نسبة السكان ضمن 15 دقيقة مشياً من مستشفى، وماذا تقول الخطة الاستراتيجية للصحة عن تحسين الوصول إلى الخدمات؟ | service_area, search_documents | service_area, search_documents | ✅ | ✅ | ❌ | ❌ | 197.3 |
| E23 | ما البيانات والطبقات التي يستخدمها هذا النظام؟ | list_layers | list_layers | ✅ | ✅ | ✅ | ✅ | 56.0 |
| E24 | كم دقيقة مشياً من مخيم بلاطة إلى أقرب صيدلية مع مراعاة الانحدار؟ | nearest_facility | nearest_facility | ✅ | ✅ | ✅ | ✅ | 61.1 |
| E25 | ما أقرب صيدلية إلى هذا الموقع؟ | nearest_facility | nearest_facility | ✅ | ✅ | ✅ | ✅ | 24.3 |
| E26 | ما عدد الصيدليات في مخيم بلاطة؟ | find_facilities, summarize_by | find_facilities | ✅ | ❌ | ✅ | ✅ | 47.3 |

Summary: {"tool": 22, "args": 21, "value": 17, "answer": 21, "n": 26, "all4": 16, "latency_s": {"median": 56.0, "max": 197.3, "min": 24.3}}

System tests: [{"id": "S1", "test": "Ollama unreachable", "mode": "fallback (rule-based, NOT an LLM)", "error": "Ollama error: ConnectionError: HTTPConnectionPool(host='127.0.0.1', port=9): Max retries exceeded with url: /api/chat (Caused by NewConnectionError(\"HTTPConnection(host='127.0.0.1', port=9): Failed to establish a new connection: [WinError 10061] No connection could be made because the target machine actively refused it\"))", "tool": ["pcbs_indicator"], "status": ["ok"], "pass": true}, {"id": "S2", "test": "MCP server unavailable", "status": "mcp_unavailable", "message": "MCP server not available: simulated MCP outage", "pass": true}]