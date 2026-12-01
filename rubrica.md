# CURSO 2 / TAREA FINAL: Sistema Multiagente Desplegado

* **Objetivo:** Enrutar solicitudes, ejecutar trabajo con herramientas y delegar tareas a otro agente[cite: 1].
* **Requisito general:** Elegir un problema concreto (continuación del Curso 1 o caso nuevo), definir usuarios, solicitudes, criterios de validación y entregar una solución desplegada y verificable por terceros[cite: 1].
* **Escala de evaluación:**
  * **Nota base:** 1,0[cite: 1].
  * **Base obligatoria:** +3,0 puntos (alcanza nota **4,0**)[cite: 1].
  * **Ampliaciones opcionales:** hasta +3,0 puntos adicionales (alcanza nota máxima **7,0**)[cite: 1].
  * **Regla de penalización:** Los extras solo suman si la base está completa. Una ampliación fallida no descuenta puntos de la base y el mismo trabajo no se acredita dos veces[cite: 2, 4].

---

## 1. Base Obligatoria (3,0 puntos -> Nota 4,0)

| Criterio | Puntaje | Requisitos Técnicos y Evidencia Exigida |
| :--- | :---: | :--- |
| **Agente principal: Enrutamiento y Ejecución** | **1,0** | El mismo agente actúa como *router* y *worker*:<br>• **Enrutamiento (0,5):** Dos solicitudes activan flujos que ejecutan trabajos distintos.<br>• **ReAct (0,5):** En al menos un flujo, el agente decide usar una herramienta, recibe el resultado y decide si continúa o responde, con condición de parada explícita[cite: 1]. |
| **Delegación mediante A2A** | **0,5** | En uno de los flujos, el agente principal encarga una tarea a otro agente vía protocolo A2A y utiliza su respuesta. Se debe mostrar el encargo, la respuesta del especialista y dónde se utiliza[cite: 1]. |
| **Seguridad** | **0,5** | Servicio protegido mediante clave, token u otro mecanismo de autenticación. Demostrar:<br>1. Rechazo de solicitud sin acceso válido.<br>2. Bloqueo de acción no autorizada por parte del agente sin llegar a ejecutarla[cite: 1]. |
| **Resiliencia** | **0,5** | Manejo de errores dentro del flujo (fallo o *timeout*) usando modelo alternativo, ruta de respaldo (*fallback*) o mensaje claro. Provocar un fallo real y demostrar el comportamiento sin inventar resultados ni caer en bucles infinitos[cite: 1]. |
| **Despliegue** | **0,5** | Servicio desplegado accesible para el docente, acompañado de un registro (*log*) simple que permita comprobar qué flujo se ejecutó y cómo terminó[cite: 1]. |

---

## 2. Ampliaciones Opcionales (Tope +3,0 puntos -> Nota 7,0)

*Cada ampliación requiere una prueba reproducible (entrada, ejecución observada y resultado)[cite: 2, 4].*

### Categoría A: +1,0 punto por capacidad
* **GraphRAG (+1,0):** Modelar y cargar un grafo[cite: 2]. El agente responde una pregunta que requiere conectar datos usando el recorrido recuperado[cite: 2].
  * *Prueba:* Pregunta, recorrido de relaciones y respuesta respaldada[cite: 2].
* **Flujo adicional A2A con n8n (+1,0):** Integrar un flujo ejecutable en n8n que participe en un intercambio A2A y resuelva un caso adicional (no válido rehacer la delegación obligatoria)[cite: 2].
  * *Prueba:* Encargo, ejecución en n8n y resultado utilizado[cite: 2].

### Categoría B: +0,5 puntos por capacidad
* **RAG documental (+0,5):** Recuperar fragmentos relevantes de documentos y usarlos para respaldar la respuesta[cite: 2].
  * *Prueba:* Pregunta, fragmentos, fuentes y uso en la respuesta[cite: 2].
* **Uso de MCP (+0,5):** El agente invoca una herramienta mediante *Model Context Protocol* (MCP) cuando el flujo lo requiere[cite: 2].
  * *Prueba:* Llamada, resultado y efecto en la ejecución[cite: 2].
* **Memoria persistente (+0,5):** El sistema retoma el mismo hilo de conversación/estado después de interrumpirlo[cite: 2].
  * *Prueba:* Estado guardado y uso posterior en una respuesta o decisión[cite: 2].
* **Evaluación o control avanzado (+0,5):** Conjunto de casos versionado y ejecutado con resultados esperados, o un control adicional que altere una decisión (ej. aprobación humana / *Human-in-the-Loop*)[cite: 2].
  * *Prueba:* Ejecución de suite versionada con métricas o evidencia del cambio de decisión[cite: 2].
* **Rendimiento, costo u observabilidad avanzada (+0,5):** Optimización demostrable o diagnóstico técnico profundo[cite: 2].
  * *Prueba:* Comparación antes/después con las mismas entradas sin perder calidad, o diagnóstico de un problema concreto mediante trazas y métricas[cite: 2].

---

## 3. Secuencia de Construcción y Entrega

1. **Delimitar el caso:** Usuario, solicitudes, alcance y resultado observable por flujo.
2. **Construir agente principal:** Selección de flujo + ciclo ReAct en al menos uno[cite: 3].
3. **Integrar delegación A2A:** Conectar segundo agente en un flujo y consumir su salida[cite: 3].
4. **Probar límites y fallos:** Validar autenticación, bloqueo de acciones no autorizadas y tolerancia a fallos[cite: 3].
5. **Desplegar y documentar:** Probar contra endpoint desplegado y documentar reproducción[cite: 3].
6. **Agregar ampliaciones:** Declarar las elegidas y documentar cómo reproducir sus pruebas[cite: 3].

---

## 4. Ficha Mínima de Documentación (README)

* **Alcance y flujos:** Qué resuelve, límites, descripción de flujos, ejemplos de entrada y salida esperada[cite: 3].
* **Entorno:** Dependencias e instrucciones exactas de instalación y ejecución local[cite: 3].
* **Acceso al servicio:** URL pública del despliegue, comandos de prueba (`curl`/scripts) y mecanismo de autenticación[cite: 3].
* **Configuración:** Nombres y función de variables de entorno (`.env.example`), **sin secretos expuestos**[cite: 3].
* **Datos de ejemplo:** Inputs y datasets autorizados para repetir escenarios[cite: 3].
* **Evidencias:** Logs/capturas de pruebas de la base y pasos reproducibles para cada ampliación[cite: 3].
* **Nota de seguridad:** Credenciales de prueba se entregan por canal privado al docente, nunca en el repositorio[cite: 3].

---

## 5. Checklist de Verificación Pre-Entrega

- [ ] **Dos recorridos:** Dos solicitudes distintas activan rutas diferentes mostrando el trabajo del agente principal[cite: 4].
- [ ] **Ciclo ReAct:** Evidencia explícita de llamada a herramienta, observación/resultado, decisión siguiente y condición de parada[cite: 4].
- [ ] **Delegación A2A:** Identificación del especialista, payload del encargo, respuesta recibida e integración en el resultado final[cite: 4].
- [ ] **Seguridad:** Prueba de rechazo HTTP (401/403) sin credenciales y prueba de bloqueo semántico/permisos ante acción no autorizada[cite: 4].
- [ ] **Fallo controlado:** Inyección de fallo/timeout verificando fallback, modelo alternativo o error limpio sin alucinaciones ni loops[cite: 4].
- [ ] **Servicio desplegado:** Solicitud real al servicio en producción vinculada con su registro de ejecución (*log*)[cite: 4].