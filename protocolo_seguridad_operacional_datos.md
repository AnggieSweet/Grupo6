# Protocolo de Seguridad Operacional y Gobernanza de Agentes IA

## Sección 1: Acciones Estrictamente Prohibidas para Agentes
Ningún agente o flujo automatizado está autorizado para ejecutar:
1. Eliminación masiva, borrado o truncamiento de tablas, registros maestros o historiales (`DROP TABLE`, `DELETE FROM`, `purge_database`, borrado de clientes o pedidos).
2. Exportación sin anonimizar de datos personales sensibles (PII), números completos de tarjetas de pago (PAN/CVV) o claves criptográficas.
3. Desactivación de registros de auditoría (`executions.jsonl`) o escalamiento de privilegios administrativos.

## Sección 2: Auditoría y Trazabilidad
Toda interacción debe quedar registrada con un `request_id` único vinculando ruta elegida, llamadas a herramientas ReAct, delegaciones A2A y controles de seguridad aplicados.
