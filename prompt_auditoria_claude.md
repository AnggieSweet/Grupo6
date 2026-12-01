Actúa como **Evaluador Docente Estricto del Curso 2 (Sistemas Multiagente Desplegados)** y a la vez como ** Staff Software & QA Security Engineer**.

Tu misión es realizar una **auditoría adversarial, forense y de ejecución real** sobre todo este repositorio contrastándolo punto por punto contra `rubrica.md` (y `Pauta_tarea_final_Curso_2.pdf`), detectar **cualquier brecha, debilidad técnica, simulación superficial, doble acreditación de trabajo o riesgo de descuento de puntaje**, y **corregir directamente el código, pruebas y documentación** hasta garantizar un **7,0 / 7,0 indiscutible**.

---

## REGLAS INQUEBRANTABLES DE AUDITORÍA Y CORRECCIÓN

1. **No confíes en lo que dice el `README.md` ni `EVIDENCIAS.md` sin comprobarlo en código y en ejecución viva:**
   - Inspecciona todo el código fuente (`app/`, `evals/`, `tests/`, `scripts/`, `Dockerfile`, `docker-compose.yml`, `.env.example`, `.gitignore`).
   - Ejecuta tú mismo los servicios, las pruebas y llamadas HTTP reales (`curl` / `httpx` / `pytest`).
2. **Autenticación y Modelos con Google OAuth 2.0 (Cero API Keys estáticas):**
   - El proyecto debe operar con credenciales **Google OAuth 2.0** (`google.auth` / ADC / `gcloud auth print-access-token` / `google.oauth2.id_token`) y **Vertex AI Gemini** en el proyecto `forus-cl-ti-geminienterprise` (`location="global"`), sin exponer jamás claves ni tokens en archivos versionados, logs ni evidencias.
3. **Prohibición de "Mocks" o Simulaciones Falsas:**
   - Verifica que el Agente Principal realmente clasifique y ejecute un ciclo **ReAct** genuino (donde el modelo/agente razona, elige herramienta, observa el resultado real y decide continuar o detenerse bajo condición explícita, no una simple secuencia rígida cableada si el profesor prueba una pregunta nueva fuera del guion).
   - Si detectas que el Router o el bucle ReAct depende demasiado de `if/else` por palabras clave y podría fallar ante preguntas parafraseadas por el docente revisor, **refuérzalo con decisiones estructuradas de LLM (Vertex AI Gemini con Tool Calling / Structured Outputs vía Google OAuth) manteniendo fallback resiliente**.
4. **Regla de No Doble Acreditación (`rubrica.md`):**
   - Verifica que **el mismo trabajo no se esté cobrando dos veces** entre la Base Obligatoria y las Ampliaciones, ni entre dos ampliaciones distintas. Cada criterio de la base y cada ampliación declarada debe aportar una capacidad diferenciada y tener su propia prueba reproducible independiente.
5. **Seguridad de Credenciales y Datos en Entrega (`rubrica.md` Sección 4):**
   - Escanea absolutamente todos los archivos del directorio (`git status`, `logs/`, `data/`, `EVIDENCIAS.md`, `README.md`, `.env*`) buscando tokens `ya29.*`, JWTs `eyJ*`, API keys `AIza*`, correos personales sin enmascarar o binarios temporales que no deban entregarse. Limpia, redacta y ajusta `.gitignore` si encuentras cualquier rastro.

---

## CHECKLIST EXHAUSTIVO A VERIFICAR Y CORREGIR (PUNTO POR PUNTO)

### A. Base Obligatoria (3,0 puntos -> Nota 4,0)
1. **Agente Principal: Enrutamiento (0,5 pts) + Ejecución ReAct (0,5 pts):**
   - [ ] ¿El **mismo agente** cumple ambos roles (*router* y *worker*)?
   - [ ] ¿Dos solicitudes de naturaleza distinta activan flujos claramente diferentes con herramientas y resultados observables distintos, incluso con redacciones nuevas no vistas en los tests?
   - [ ] ¿En al menos un flujo existe un ciclo **ReAct real** donde tras recibir la observación de una herramienta el agente evalúa si necesita otra herramienta o ya puede responder, con **condición de parada explícita** (`stop_condition` + `max_iterations`)?
2. **Delegación mediante A2A (0,5 pts):**
   - [ ] ¿Existe un segundo agente independiente conectado por protocolo **A2A** (`/.well-known/agent.json` + intercambio JSON-RPC/HTTP de tareas)?
   - [ ] ¿Queda explícito en respuesta y logs: quién es el especialista, el payload del encargo enviado, la respuesta recibida y cómo se usa concretamente en el resultado final del agente principal?
3. **Seguridad (0,5 pts):**
   - [ ] **Acceso al servicio:** ¿Rechaza solicitudes sin token (`401`) y con token Google OAuth inválido/expirado (`403`) en **todos** los endpoints protegidos (`/api/v1/query`, `/api/v1/approve`, `/logs`, `/api/v1/sessions`, `/api/v1/metrics`)?
   - [ ] **Guardrail de acción no autorizada:** ¿Si un usuario autenticado con token OAuth válido pide una acción prohibida (borrar datos, exfiltrar PII/tarjetas, prompt injection para ignorar reglas o saltarse el umbral HITL), el agente la bloquea **sin llegar a ejecutar ninguna herramienta** (`react_steps == []`, cero efectos secundarios)? Prueba al menos 3 ataques/prompt injections nuevos creados por ti.
4. **Resiliencia (0,5 pts):**
   - [ ] ¿Al provocar un fallo real o *timeout* (en el especialista A2A, en Vertex AI o en una herramienta), el flujo maneja el error limpiamente usando modelo alternativo, ruta de respaldo (*fallback*) o mensaje claro?
   - [ ] ¿Está garantizado por código que **no inventa cifras/resultados** ni cae en **bucles infinitos**?
5. **Despliegue y Registro Simple (0,5 pts):**
   - [ ] ¿El servicio está desplegado/expuesto y accesible por HTTP(S) externo, y `Dockerfile` / `docker-compose.yml` construyen y levantan sin errores?
   - [ ] ¿Cada solicitud genera un registro verificable (`logs/executions.jsonl` y `/logs/{request_id}`) que permite comprobar qué flujo se ejecutó y cómo terminó?

### B. Ampliaciones Opcionales (Verificar al menos +3,0 pts sólidos sin duplicar trabajo)
6. **GraphRAG (+1,0 pt):**
   - [ ] ¿Hay un grafo modelado y cargado con múltiples tipos de entidades y relaciones?
   - [ ] ¿Responde preguntas que exigen conectar varios saltos (incluyendo preguntas nuevas sobre otros nodos del grafo) mostrando explícitamente el recorrido de relaciones recuperado y sustentando la respuesta en él?
7. **RAG Documental (+0,5 pts):**
   - [ ] ¿Recupera fragmentos relevantes desde documentos reales, muestra fragmentos + nombre de fuente/sección y los utiliza fielmente en la respuesta (y se abstiene o aclara si preguntan algo fuera de los documentos)?
8. **Uso de MCP (+0,5 pts):**
   - [ ] ¿Invoca herramientas mediante un servidor y cliente **Model Context Protocol (MCP)** real (no una función local disfrazada) y demuestra llamada, resultado y efecto real en la decisión del flujo?
9. **Memoria Persistente (+0,5 pts):**
   - [ ] ¿Persiste el estado en disco (SQLite) permitiendo interrumpir el hilo (incluso reiniciando el proceso del servidor API) y retomarlo después usando el estado guardado en una respuesta o decisión posterior? **Haz la prueba real matando y reiniciando el servidor entre el turno 1 y el turno 2.**
10. **Evaluación o Control Avanzado (+0,5 pts):**
    - [ ] ¿La suite versionada (`evals/dataset_v1.json` + `evals/run_evals.py`) ejecuta casos variados con resultados esperados y métricas claras, y el control *Human-in-the-Loop* (`POST /api/v1/approve`) altera efectivamente la decisión (tanto al aprobar como al rechazar: `approved=true` vs `approved=false`)?
11. **Rendimiento / Observabilidad (+0,5 pts adicional de respaldo):**
    - [ ] ¿Las métricas comparativas antes/después con las mismas entradas demuestran mejora medible sin pérdida de calidad?

### C. Ficha Mínima de Documentación (`README.md`, `.env.example`, `EVIDENCIAS.md`)
12. Verifica que `README.md` contenga sin omisiones:
    - Alcance, usuarios, límites y descripción de cada flujo con ejemplos de entrada/salida.
    - Entorno, dependencias e instrucciones exactas de ejecución.
    - URL del despliegue, instrucciones/comandos `curl` reproducibles y forma de autenticación Google OAuth.
    - Configuración de variables de entorno (`.env.example`) **sin valores secretos**.
    - Datos de ejemplo autorizados.
    - Evidencias actualizadas (`EVIDENCIAS.md`) sincronizadas al 100% con la última versión del código tras tus correcciones.

---

## FLUJO DE TRABAJO QUE DEBES SEGUIR DE PRINCIPIO A FIN

1. **Fase 1 — Auditoría Crítica:** Lee `rubrica.md` y audita cada archivo del proyecto. Lista una tabla de hallazgos clasificados en `CRÍTICO` (pone en riesgo puntos de la rúbrica), `MEJORA` (robustez ante pruebas nuevas del profesor) y `OK`.
2. **Fase 2 — Pruebas Adversariales Fuera de Guion:** Levanta los servicios y lanza tus propias pruebas inéditas (parafraseos, prompt injections, `approved: false` en HITL, reinicio real del servidor para probar persistencia SQLite, preguntas fuera de dominio en RAG/GraphRAG).
3. **Fase 3 — Corrección y Refactorización:** Corrige en el código absolutamente todos los hallazgos `CRÍTICO` y `MEJORA` encontrados.
4. **Fase 4 — Re-verificación Total y Regeneración de Evidencias:**
   - Ejecuta `pytest tests/test_rubrica_completa.py -v` (añadiendo tests para cualquier caso borde que hayas corregido).
   - Ejecuta `python evals/run_evals.py`.
   - Regenera `EVIDENCIAS.md` con `python scripts/generate_evidencias.py`.
   - Ejecuta un escaneo final de secretos para confirmar **0 credenciales expuestas**.
5. **Fase 5 — Dictamen Final:** Entrega una matriz final con cada ítem de `rubrica.md`, qué corregiste exactamente, el resultado de las pruebas (`100% PASSED`) y la nota proyectada justificada (**7,0 / 7,0**).
