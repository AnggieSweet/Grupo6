# Estado de la rúbrica y pendientes — OmniOps (Curso 2, Tarea Final)

Verificado el 28-11-2026 contra `rubrica.md` con servicios reales: Google OAuth 2.0 y Vertex AI Gemini, sin simulaciones.

- `pytest tests/test_rubrica_completa.py`: **38/38 aprobados**.
- `evals/dataset_v1.json` v1.1.0: **16/16 casos** y **100 %** de rutas correctas.
- `scripts/scan_secrets.py`: **0 credenciales expuestas**.

## Resumen

Todo lo que se evalúa con código está implementado y probado. **Queda un solo pendiente que pone puntaje en riesgo: el despliegue público permanente** (punto 1). Lo demás son mejoras de robustez u opcionales.

| Criterio | Puntaje | Estado | Prueba |
|---|---|---|---|
| Enrutamiento | 0,5 | ✅ Hecho | `test_01`, `test_01b` |
| ReAct con condición de parada | 0,5 | ✅ Hecho | `test_02`, `test_02b`, `test_02c` |
| Delegación A2A | 0,5 | ✅ Hecho | `test_03` |
| Seguridad (401/403 y bloqueo) | 0,5 | ✅ Hecho | `test_04`, `test_05` |
| Resiliencia | 0,5 | ✅ Hecho | `test_06`, `test_06b`, `test_06c` |
| Despliegue y registro | 0,5 | ⚠️ **Registro hecho; falta despliegue permanente** | `test_07` |
| GraphRAG | +1,0 | ✅ Hecho | `test_08`, `test_08b` |
| RAG documental | +0,5 | ✅ Hecho | `test_09`, `test_09b` |
| MCP | +0,5 | ✅ Hecho | `test_10` |
| Memoria persistente | +0,5 | ✅ Hecho | `test_11` (reinicio real del proceso) |
| Evaluación / HITL | +0,5 | ✅ Hecho | `test_12`, `test_13` |
| Rendimiento (respaldo, no suma sobre el tope) | (+0,5) | ✅ Hecho | `test_14` |

**Nota proyectada:** 7,0 si el punto 1 se resuelve antes de la revisión. Si el docente no logra acceder al servicio, se arriesga el 0,5 de despliegue y la nota baja a 6,5.

---

## 1. Pendiente crítico: despliegue público permanente

**Situación actual.** El servicio solo se ha expuesto con un túnel temporal de Cloudflare (`cloudflared tunnel --url http://127.0.0.1:8000`) desde un computador personal. Hoy está **apagado**. Además, cada vez que se abre el túnel la URL cambia; la del README (`west-sur-migration-pair.trycloudflare.com`) ya no responde.

**Por qué importa.** La rúbrica pide un "servicio desplegado accesible para el docente" y una "solicitud real al servicio en producción vinculada con su registro".

**Qué hacer (elegir una opción):**

1. **Recomendado: Cloud Run** (URL fija; Vertex se autentica con la cuenta de servicio, sin claves en el repositorio):

   ```bash
   gcloud run deploy omniops-multiagent --source . --region us-central1 --allow-unauthenticated \
     --set-env-vars GOOGLE_AUTH_MODE=google_oauth,ENABLE_VERTEX_LLM=true,GOOGLE_CLOUD_PROJECT=forus-cl-ti-geminienterprise,VERTEX_LOCATION=global
   ```

   - La cuenta de servicio de Cloud Run necesita el rol `roles/aiplatform.user`.
   - `--allow-unauthenticated` solo abre la red: la API sigue exigiendo Google OAuth en cada endpoint protegido.
   - Requiere permiso para desplegar en el proyecto de GCP. Si no se tiene, usar un proyecto propio.
2. **Alternativa: túnel durante la ventana de revisión.** Levantar `python scripts/start_services.py` y el túnel, y mantener el equipo encendido mientras el docente revisa.

**Después de desplegar:**

1. Actualizar la URL en `README.md` (sección 4).
2. Regenerar las evidencias con `PUBLIC_DEPLOYED_URL=<url> python scripts/generate_evidencias.py`. Así la sección "Despliegue público" de `EVIDENCIAS.md` queda con una solicitud real y su `/logs/{request_id}`. Hoy esa sección dice "PUBLIC_DEPLOYED_URL no definido".

## 2. Pendientes de verificación (no restan puntaje por sí solos)

| Ítem | Detalle | Acción |
|---|---|---|
| Docker no verificado | El daemon de Docker no estaba activo al auditar; `docker compose up --build` no se ha ejecutado con el código actual. | Encender Docker Desktop y ejecutar `docker compose up --build`. Probar `GET :8000/health` y una consulta. |
| Credenciales de Vertex dentro del contenedor | El contenedor no tiene `gcloud`. Sin credenciales, el agente funciona en modo degradado (router y planificador deterministas), lo que queda trazado pero no usa Gemini. | Montar el ADC (`GOOGLE_APPLICATION_CREDENTIALS`) en `docker-compose.yml` o usar Cloud Run con una cuenta de servicio. |
| Variabilidad del LLM | Las decisiones las toma Gemini. En la auditoría apareció 1 falla en 38 (pregunta sobre dos órdenes); se corrigió y quedó con el test `test_02c`. | Antes de entregar, correr una vez `pytest tests/test_rubrica_completa.py -v` (≈9 min) y `python evals/run_evals.py`. |

## 3. Mejoras opcionales (robustez ante preguntas nuevas del docente)

| Mejora | Por qué | Esfuerzo |
|---|---|---|
| Latencia | Una consulta logística completa tarda 15–25 s (≈6 decisiones de Gemini, y cada llamada MCP lanza el servidor por stdio). Se puede reutilizar una sesión MCP persistente. | Medio |
| `user_role` declarado por el cliente | El rol viaja en el cuerpo de la solicitud. Hoy solo limita al rol `guest`; la autorización real es la identidad OAuth. Se podría derivar el rol del correo verificado (por ejemplo, una lista de supervisores para `/api/v1/approve`). | Bajo |
| Aprobador HITL | `reviewer` es texto libre. Conviene registrar como aprobador la identidad OAuth enmascarada de quien llama a `/api/v1/approve`. | Bajo |
| Datos de ejemplo | 4 órdenes, 3 SKU y 17 nodos. Ante preguntas sobre entidades inexistentes, el agente responde "no existe" sin inventar (probado con `ORD-1234`). | — |

## 4. Ampliación no implementada (opcional)

- **Flujo adicional A2A con n8n (+1,0).** El archivo `workflows/n8n_a2a_escalation_workflow.json` es solo un borrador y **no se declara** para puntaje.
  - Implementarlo exigiría un n8n ejecutándose, que el agente principal le encargue un caso nuevo (distinto de la delegación obligatoria) y usar su respuesta.
  - No es necesario para el 7,0, porque el tope de +3,0 ya está cubierto. Serviría como respaldo si alguna ampliación fuese rechazada.

## 5. Cómo reproducir (para el equipo)

```bash
pip install -r requirements.txt
gcloud auth login                       # cada integrante con su propia cuenta Google
python scripts/start_services.py        # A2A en :8001 y API en :8000
export OAUTH_TOKEN="$(gcloud auth print-access-token)"
pytest tests/test_rubrica_completa.py -v
python evals/run_evals.py
python scripts/generate_evidencias.py
python scripts/scan_secrets.py
```

> Para usar Vertex AI, cada integrante necesita acceso al proyecto `forus-cl-ti-geminienterprise` o a uno propio (cambiar `GOOGLE_CLOUD_PROJECT` en `.env`). Sin ese acceso el sistema sigue funcionando en modo degradado. Nunca agregar `.env` ni tokens al repositorio ni al .zip.
