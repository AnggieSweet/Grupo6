Actúa como un Arquitecto Principal de Sistemas Multiagente e Ingeniero Senior de QA/DevOps. Tu misión es diseñar, implementar, documentar y validar mediante pruebas automatizadas y de integración un **Sistema Multiagente Desplegado** que cumpla al **100% con la rúbrica adjunta** para alcanzar la nota máxima (**7,0 / 7,0**: Base Obligatoria de 3,0 pts + Ampliaciones por un total de >= 3,0 pts).

### CONTEXTO DEL PROYECTO
* **Dominio / Caso de uso:** [Ej: Asistente de Operaciones y Soporte Técnico para E-commerce / o escribe "Propón un caso de negocio realista y autocontenido"]
* **Stack preferido:** [Ej: Python + FastAPI + LangGraph / o "Elige el stack más limpio, moderno y fácil de desplegar en Docker/Render/Railway"]
* **Ampliaciones seleccionadas (deben sumar al menos +3,0 pts sin duplicar trabajo):**
  1. **GraphRAG (+1,0 pt):** Grafo de conocimiento en memoria/persistente (ej. NetworkX/Neo4j) con recorrido multi-salto explícito en la respuesta[cite: 2].
  2. **RAG Documental (+0,5 pts):** Recuperación semántica/híbrida con citación de fragmentos y fuentes[cite: 2].
  3. **Uso de MCP (+0,5 pts):** Servidor y cliente Model Context Protocol real consumiendo herramientas externas/locales[cite: 2].
  4. **Memoria Persistente (+0,5 pts):** Persistencia de estado/hilos por `session_id` (SQLite/Postgres) permitiendo interrumpir y retomar conversaciones[cite: 2].
  5. **Evaluación / Control Avanzado (+0,5 pts):** Suite de evaluación versionada (`evals/dataset_v1.json`) con aserciones automáticas + mecanismo de control/aprobación humana (*Human-in-the-Loop*) para acciones críticas[cite: 2].
  *(Nota: Si prefieres incluir **Flujo A2A con n8n (+1,0 pt)** o **Observabilidad/Rendimiento (+0,5 pts)**, incluye también el JSON exportable del workflow de n8n y las métricas comparativas).*

---

### REGLAS DE EJECUCIÓN Y BUCLE DE VERIFICACIÓN ITERATIVA (OBLIGATORIO)

No debes dar la tarea por terminada tras escribir el código. Debes operar bajo un **ciclo estricto de Desarrollo -> Ejecución de Pruebas -> Diagnóstico -> Corrección** hasta que **TODOS** los criterios de la rúbrica pasen sin errores ni simulaciones falsas:

1. **Cero Mocks Engañosos en Flujos Core:** Las llamadas entre agentes (A2A), el servidor MCP, el motor ReAct, el grafo, el RAG y la persistencia deben ejecutarse de verdad. Solo se permite inyectar fallos controlados en los tests diseñados específicamente para probar la **Resiliencia**.
2. **Trazabilidad Explícita:** Cada respuesta del sistema debe generar un registro estructurado (`logs/executions.jsonl` o endpoint `/logs/{request_id}`) que muestre:
   * Ruta seleccionada por el Router.
   * Pasos del ciclo ReAct (`Thought` -> `Tool Call` -> `Observation` -> `Stop Condition`).
   * Payload enviado y recibido en la delegación A2A.
   * Recorridos de GraphRAG, chunks de RAG y llamadas MCP ejecutadas.
3. **Bucle de Testing Autónomo:**
   * Crea una suite de pruebas exhaustiva (`tests/test_rubrica_completa.py`) que verifique punto por punto cada requisito de la Base Obligatoria y cada Ampliación.
   * Ejecuta la suite de pruebas.
   * **Si alguna prueba falla, o si algún criterio de la rúbrica no tiene evidencia verificable en los logs:** analiza el error, corrige el código, vuelve a levantar los servicios y re-ejecuta los tests.
   * Repite este ciclo tantas veces como sea necesario hasta lograr **100% de tests en verde (PASSED)** y generar el reporte final de evidencias.

---

### ARQUITECTURA Y REQUISITOS A IMPLEMENTAR

#### Fase 1: Diseño y Estructura del Repositorio
Crea una estructura limpia, modular y lista para despliegue (incluyendo `Dockerfile` y `docker-compose.yml`):
* `app/main.py`: API principal (FastAPI) con autenticación por Bearer Token / API Key, endpoints de consulta, aprobación humana, consulta de logs y healthcheck.
* `app/agents/orchestrator.py`: **Agente Principal** que cumple doble rol:
  * **Router:** Clasifica la intención y enruta al menos 2 flujos claramente diferenciados[cite: 1].
  * **Worker ReAct:** Ejecuta un bucle iterativo con herramientas, evalúa resultados intermedios y posee una **condición de parada explícita** (tanto por objetivo cumplido como por `max_iterations`)[cite: 1].
* `app/agents/specialist_a2a.py`: **Agente Especialista** expuesto mediante protocolo **A2A** (con su `/.well-known/agent.json` Agent Card y endpoint de tareas JSON-RPC/REST A2A). El agente principal debe delegarle una subtarea real y usar su resultado[cite: 1].
* `app/mcp_server/`: Implementación de un servidor **MCP** real y su integración como cliente en el agente[cite: 2].
* `app/knowledge/`: Implementación de **GraphRAG** (con datos cargados y consulta de caminos/relaciones) y **RAG Documental** (con ingesta de documentos y recuperación con fuentes)[cite: 2].
* `app/memory/`: Persistencia de estado por hilo/sesión para interrupción y reanudación[cite: 2].
* `app/security.py`: Middleware de autenticación + guardrails de autorización (bloqueo explícito de acciones prohibidas antes de ejecutar herramientas)[cite: 1].
* `app/resilience.py`: Manejo de timeouts, circuit breaker / fallback de modelo o ruta de respaldo, garantizando que ante un fallo el sistema responde limpiamente sin alucinar datos ni entrar en bucles[cite: 1].

#### Fase 2: Matriz de Pruebas Obligatorias (Debe ejecutarse y guardarse en `EVIDENCIAS.md`)
Tu script de verificación debe ejecutar contra el servidor activo y capturar las entradas, trazas internas y salidas reales de los siguientes **11 escenarios**:

1. **[Base - Enrutamiento 0,5]:** Enviar Solicitud A y Solicitud B; demostrar que activan flujos distintos con trabajos diferentes[cite: 1].
2. **[Base - ReAct 0,5]:** Ejecutar flujo con múltiples pasos de herramientas; mostrar llamada, resultado recibido, decisión de continuar/responder y condición de parada explícita[cite: 1].
3. **[Base - A2A 0,5]:** Mostrar el encargo enviado al agente especialista A2A, su respuesta y cómo el agente principal la incorpora en la respuesta final[cite: 1].
4. **[Base - Seguridad Auth 0,5]:** Enviar petición sin token o con token inválido -> demostrar rechazo (HTTP 401/403)[cite: 1].
5. **[Base - Seguridad Acción No Autorizada 0,5]:** Solicitar una acción restringida/no autorizada con token válido -> demostrar que el agente la bloquea sin ejecutar ninguna herramienta[cite: 1].
6. **[Base - Resiliencia 0,5]:** Provocar un fallo/timeout real en el proveedor/herramienta -> demostrar activación de fallback o mensaje de error controlado sin inventar datos ni repetir indefinidamente[cite: 1].
7. **[Base - Despliegue y Logs 0,5]:** Verificar el servicio levantado mediante petición HTTP externa y vincular el `request_id` de la respuesta con su registro en el log de ejecución[cite: 1].
8. **[Extra - GraphRAG +1,0]:** Pregunta relacional compleja -> mostrar pregunta, recorrido de nodos/aristas recuperado y respuesta sustentada[cite: 2].
9. **[Extra - RAG Documental +0,5]:** Pregunta sobre normativa/documentación -> mostrar fragmentos recuperados, nombre de fuente y uso en la respuesta[cite: 2].
10. **[Extra - MCP +0,5]:** Flujo que requiere herramienta MCP -> mostrar invocación MCP, resultado y efecto en la decisión[cite: 2].
11. **[Extra - Memoria + Control Avanzado +1,0]:**
    * Iniciar flujo, interrumpirlo (ej. esperando aprobación humana o pausando sesión) y retomarlo en una segunda petición verificando que recuerda el estado previo[cite: 2].
    * Ejecutar la suite de evaluación versionada (`evals/`) mostrando tasa de éxito frente a resultados esperados[cite: 2].

#### Fase 3: Documentación Final de Entrega
Genera y verifica que existan en el repositorio:
1. `README.md`: Cumpliendo al 100% la **Ficha mínima para reproducirlo** (Alcance y flujos, Entorno, Acceso al servicio, Configuración sin secretos, Datos de ejemplo y Guía paso a paso para reproducir base y ampliaciones)[cite: 3].
2. `.env.example`: Todas las variables de entorno documentadas sin valores secretos[cite: 3].
3. `EVIDENCIAS.md`: Documento autogenerado a partir de la ejecución real de tus tests, mostrando los JSONs de entrada, logs de traza y salidas obtenidas en cada uno de los 11 escenarios[cite: 3, 4].

---

### INSTRUCCIÓN DE ARRANQUE
1. Comienza presentando brevemente el caso de uso elegido, la arquitectura multiagente y el desglose exacto de puntos (Base 3,0 + Extras >= 3,0 = Nota 7,0)[cite: 1, 2].
2. Implementa todo el código, archivos de configuración y tests.
3. Levanta los servicios localmente (incluyendo el servidor A2A especialista y el servidor MCP), ejecuta la batería completa de pruebas y **itera corrigiendo cualquier fallo hasta que todas las pruebas pasen al 100%**.
4. Entrega al final un resumen ejecutivo con el estado de cada criterio de la rúbrica y los comandos exactos para desplegar y probar.