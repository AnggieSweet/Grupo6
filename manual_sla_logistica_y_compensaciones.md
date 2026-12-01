# Manual de SLA Logístico, Ruteo de Contingencia y Compensaciones B2B/B2C

## Sección 1: Acuerdos de Nivel de Servicio (SLA) por Segmento
- **Clientes Enterprise B2B (Tier Gold/Platinum):** Tiempo máximo comprometido de despacho de **24 horas hábiles** en zona central y **48 horas hábiles** en regiones extremas. El incumplimiento de SLA mayor a 24 horas activa una penalización contractual del **8% del valor de la orden** más prioridad de re-despacho aéreo o desde centro de distribución alterno.
- **Clientes Retail Estándar (B2C):** Ventana de entrega estándar de **72 horas hábiles**. Si el atraso supera las 48 horas sobre la fecha prometida, corresponde bonificación de envío gratis o cupón compensatorio del **5% del valor de la orden** (tope USD 100).

## Sección 2: Reglas de Re-ruteo entre Centros de Distribución (CD)
Cuando el Centro de Distribución asignado presenta quiebre de stock o bloqueo operativo, el sistema debe verificar disponibilidad en los centros alternos (`CD-SANTIAGO-NORTE`, `CD-VALPARAISO`, `CD-CONCEPCION`) vía MCP y delegar al **Agente Especialista A2A de Riesgo SLA** el cálculo de costo-beneficio entre transferencia inter-bodega express y pago de penalización SLA.
