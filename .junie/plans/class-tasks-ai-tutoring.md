---
sessionId: session-261128-132730-1p63
---

# Requirements

### Objetivo
Dar a cada administrador docente estadísticas por clase basadas en los datos que ya persiste el backend y una nota orientativa para planificar las próximas clases y tareas. El análisis de ejecuciones y errores queda aplazado hasta acordar el lenguaje de grafos.

### Alcance funcional
- Mostrar una fila por cada estudiante matriculado, incluso sin actividad, con los datos actualmente disponibles: tareas con sesión de tutoría, preguntas, respuestas escritas y pistas desbloqueadas, con desglose por tarea.
- Mostrar estadísticas agregadas de clase y tarea: estudiantes matriculados/activos, tareas con actividad de tutoría, preguntas, respuestas y pistas. Permitir consultar la clase completa o filtrar por tarea y periodo cuando los timestamps persistidos lo permitan.
- Generar una nota formativa sobre patrones observados y posibles próximos temas/tareas. La nota es orientativa; el profesor decide qué enseñar y qué asignar.
- Entregar al frontend un contrato de API documentado en `FRONTEND.md`; la interfaz visual del panel se implementa en el otro repositorio.
- No reportar ejecuciones ni errores de código como métricas hasta que exista un evaluador y telemetría backend verificable.

### Fuera de alcance
- Crear o publicar tareas automáticamente a partir de la nota de IA.
- Tratar el `error_context` enviado por el navegador como una medición verificada.
- Implementar ahora el editor, el DSL o la ejecución de grafos; se abordarán cuando se acuerde su formato con el frontend.
- Ejecutar código arbitrario fuera de un intérprete backend limitado al lenguaje de grafos acordado.

# Technical Design

### Implementación actual
`app/routes/tasks.py` ya implementa crear/listar/consultar tareas y el ciclo de pregunta → respuesta escrita → pista. `app/models/task.py` mapea `Task` y `StudentAISession`; `StudentAISession.current_hint_level` y `messages` conservan actividad de tutoría por alumno/tarea. `app/services/task_tutor.py` usa IA, pero cualquier feedback de ejecución que recibe procede del cliente y no está verificado; no se usará para métricas. `FRONTEND.md` advierte que todavía no existe ejecución ni evaluación backend de grafos.

`app/routes/classes.py` autoriza profesores administradores con `ClassAdmin` y obtiene matrículas desde `ClassEnrollment`; estas comprobaciones son el patrón para proteger informes. `app/main.py` registra routers, configura SQLAlchemy asíncrono y proporciona `AsyncOpenAI` en `app.state`. No hay servicio de analítica ni endpoint de informes. La referencia de esquema aportada enumera `class_ai_insights`, pero el estado del PostgreSQL real no se ha verificado y las migraciones del proyecto son manuales.

### Decisiones
- Mantener FastAPI y SQLAlchemy async; separar agregación y generación de la nota en servicios, sin añadir una cola en esta entrega.
- Calcular métricas únicamente desde matrículas, tareas y sesiones de tutoría persistidas. Contar pistas desbloqueadas desde `current_hint_level` y preguntas/respuestas desde mensajes persistidos con timestamp.
- Dejar ejecuciones, fallos y errores por nodo/categoría fuera del informe actual; el contexto de error que envía el navegador no es una medición verificada.
- Incluir a todos los alumnos matriculados mediante la lista de `ClassEnrollment`, también los que tengan métricas cero. Solo los administradores de esa clase pueden consultar el informe.
- Generar la nota con estadísticas agregadas y sin nombres/correos. Evaluar el umbral de datos al consultar el informe, guardar la instantánea en `class_ai_insights` y evitar llamadas repetidas si no hay suficiente actividad nueva; si OpenAI no está disponible, los números siguen respondiendo.

### Cambios propuestos
Añadir un reporte que combine matrículas, tareas y sesiones del tutor, incluyendo filas sin actividad y métricas calculadas solo desde registros disponibles. Mapear `class_ai_insights` para guardar notas agregadas; permitir que una instantánea represente a toda la clase mediante un cambio aditivo si el `task_id` existente es obligatorio. No crear ahora un intérprete ni métricas de ejecución.

Añadir un servicio de analítica que combine matrículas, tareas y sesiones del tutor. Un endpoint docente devolverá el desglose por alumno y tarea, las métricas agregadas y la nota formativa disponible. La generación de IA usará únicamente agregados anonimizados; las cifras se calcularán en el backend y las recomendaciones serán cualitativas. Persistir las notas con el número de eventos analizados para evitar llamadas innecesarias al modelo. La analítica de ejecuciones y errores queda aplazada hasta acordar el DSL con el frontend.

### Componentes y ubicación
- El ejecutor de grafos y la telemetría de ejecución quedan aplazados hasta acordar el DSL con el frontend.
- `app/models/task.py` y `app/models/__init__.py`: mapear las instantáneas de `class_ai_insights`.
- `app/services/class_analytics.py`, `app/schemas/analytics.py` y `app/routes/analytics.py`: métricas deterministas, contrato de reporte y generación de la nota orientativa.
- `app/main.py`: registrar el router de analítica; `FRONTEND.md`: documentar endpoints, filtros, campos y estados sin actividad.

### Flujo de componentes
El servicio de analítica combina matrícula, tareas y mensajes de tutoría persistidos para devolver filas por alumno y estadísticas generales. Cuando se alcanza el umbral configurado, OpenAI recibe solo agregados anonimizados y la nota se guarda como `class_ai_insights`. La telemetría de ejecución se incorporará en una fase posterior, una vez acordado el DSL.

```mermaid
graph LR
U[Student tutor sessions] --> D[(PostgreSQL)]
T[Teacher dashboard] --> A[Analytics API]
A --> D
A --> M[Student rows and totals]
A --> O[OpenAI aggregate note]
O --> I[(Class insight snapshot)]
M --> T
I --> A
```

### Riesgos
Las sesiones actuales no prueban ejecuciones ni errores de código y quizá no contengan datos suficientes para recomendaciones útiles; el informe debe indicar claramente esos límites y estados vacíos. Los informes pueden revelar datos educativos sensibles, por lo que deben restringirse por clase y la IA no debe recibir datos identificables. La nota generada es orientación, no una evaluación pedagógica infalible. El análisis de ejecución queda pendiente del contrato de grafos.

### Ampliación solicitada: persistencia de nodos iniciales
- Verificar el PostgreSQL real configurado por la aplicación y consultar el esquema actual antes de aplicar cambios.
- Guardar los nodos del grafo inicial de una tarea en una tabla propia junto con la posición inicial, preservando el JSON del nodo sin inventar semántica de ejecución.
- No implementar el editor, definir el lenguaje de grafos ni ejecutar grafos; adaptar el contrato cuando se reciba el formato acordado con el frontend.

### Ampliación solicitada: rendimiento y calificación manual
- Ampliar el informe por alumno y tarea con ejecuciones y errores leídos únicamente de eventos `task_events` persistidos; no aceptar el `error_context` del navegador como telemetría verificada ni inventar un evaluador de grafos.
- Mostrar preguntas, respuestas, pistas y duración entre la primera apertura registrada de una tarea y su resolución registrada. Si no existen marcas temporales fiables, devolver duración no disponible.
- Permitir que un administrador docente registre y actualice la calificación manual de cada estudiante por tarea (escala de 0 a 10), sin que la IA la calcule o modifique.
- Agregar errores por categoría para identificar fallos comunes de la clase y conservar la inclusión de todos los alumnos matriculados.
- Documentar claramente que contar eventos persistidos no implementa por sí mismo el ejecutor; las métricas solo estarán disponibles si un componente confiable escribe esos eventos.

# Testing

### Validaciones
- Probar modelos y compatibilidad con `class_ai_insights` existente; no recrear las tablas de la referencia.
- Probar que el informe incluye a todos los matriculados, incluidos alumnos sin actividad, y que suma correctamente preguntas, respuestas y pistas por alumno, tarea y clase.
- Probar acceso exclusivo de administradores de la clase; un docente no administrador y un alumno no pueden consultar reportes.
- Probar filtros por tarea/periodo, clases sin actividad y semántica de contadores disponibles/no disponibles.
- Con OpenAI simulado, comprobar el umbral, el almacenamiento/reutilización de la nota, la ausencia de nombres/correos en el contexto y que un fallo de IA no impide devolver estadísticas.
- Actualizar y verificar los contratos y ejemplos de `FRONTEND.md`; las pruebas no usarán credenciales reales ni servicios externos.

# Delivery Steps

### ✓ Step 1: Exponer estadísticas basadas en los datos actuales
Los administradores consultan métricas de matrícula, tareas y tutoría persistida sin presentar ejecuciones o errores no verificados.
- Añadir `app/schemas/analytics.py`, `app/services/class_analytics.py` y `app/routes/analytics.py`; registrar el router en `app/main.py`.
- Implementar `GET /classes/{class_id}/analytics` con filtro opcional por tarea y periodo; autorizar mediante `ClassAdmin`.
- Devolver una fila por cada `ClassEnrollment`, incluyendo tareas con actividad, preguntas, respuestas y pistas desde `StudentAISession`; indicar que las métricas de ejecución/errores no están disponibles todavía.
- Devolver agregados con semántica explícita y probar permisos, alumnos sin actividad, filtros y sumas exactas.

### ✓ Step 2: Añadir recomendaciones orientativas de IA
La nota se crea a partir de estadísticas suficientes y anonimizadas, y no automatiza decisiones docentes.
- Evaluar un umbral configurable de actividad al cargar el informe y generar/actualizar la nota solo si hay suficientes eventos nuevos desde la última instantánea.
- Enviar a `app.state.openai_client` únicamente tendencias agregadas sin nombres ni correos; guardar la nota en `class_ai_insights` y adaptar aditivamente el esquema para notas de clase si hace falta.
- Mantener las cifras calculadas por SQL/backend, devolver la última nota disponible si OpenAI falla y dejar claro que las sugerencias no crean ni publican tareas.
- Probar cliente IA simulado, umbral, caché y respuesta sin IA.

### ✓ Step 3: Documentar el contrato frontend y dejar límites claros
El frontend puede integrar los informes y recomendaciones presentes sin depender de un ejecutor todavía inexistente.
- Actualizar `FRONTEND.md` con endpoint, filtros, campos de respuesta, estados vacíos y semántica de cada contador.
- Explicar que ejecuciones y errores verificados quedan pendientes del DSL y que las sugerencias no crean ni publican tareas.
- Validar ejemplos y contratos documentados; ejecutar las pruebas pertinentes sin credenciales ni servicios externos.

### ✓ Step 4: Ampliar persistencia para rendimiento y calificación docente
Los modelos representan los eventos de ejecución, los tiempos de resolución y la calificación manual sin atribuir confianza a datos enviados directamente por el navegador.
- Revisar los modelos actuales y el contrato existente de `task_events` y `student_task_progress`.
- Mapear los eventos de ejecución y añadir los campos de inicio/calificación que falten mediante una migración manual aditiva.
- Conservar la nota por tarea y alumno en escala 0–10; registrar inicio al abrir por primera vez y duración solo cuando haya una resolución persistida.
- Añadir pruebas de modelos y migración/contrato; no conectar ni alterar la base real en esta etapa.

### ✓ Step 5: Reportar rendimiento individual y patrones comunes
El informe docente muestra errores y duración disponibles junto a tutoría y calificación, con agregados de clase verificables.
- Extender el endpoint de analítica con ejecuciones, errores por categoría, preguntas/respuestas/pistas, tiempo de resolución y nota manual por tarea y alumno.
- Añadir un endpoint docente para asignar o actualizar la nota, limitado a administradores de la clase y estudiantes matriculados.
- Agregar los fallos comunes desde los eventos persistidos y distinguir métricas no disponibles de contadores cuyo valor real sea cero.
- Probar permisos, alumno sin actividad, datos incompletos, exactitud de agregados y filtros existentes.

### ✓ Step 6: Actualizar contrato frontend y validar el flujo ampliado
El frontend puede mostrar las estadísticas, los fallos comunes y las notas docentes con semántica inequívoca.
- Documentar payloads, respuestas, escala de nota, duración, errores, filtros y estados de disponibilidad en `FRONTEND.md`.
- Aclarar que el backend aún no ejecuta grafos; las métricas de error solo reflejan eventos persistidos por una fuente confiable.
- Ejecutar la suite pertinente, validar OpenAPI y revisar `git diff --check`.

### ✓ Step 7: Verificar el PostgreSQL real y el esquema actual
La conectividad y la estructura real se confirman sin revelar credenciales ni modificar tablas existentes.
- Conectar mediante la configuración local ya existente sin imprimir `DATABASE_URL` ni otros secretos.
- Verificar base de datos, versión y existencia/columnas de `tasks` y de las tablas que condicionen la migración de nodos.
- No ejecutar escrituras ni migraciones durante esta verificación.

### ✓ Step 8: Persistir nodos y posiciones iniciales
Los nodos del grafo inicial de cada tarea se pueden guardar sin acoplar la base de datos a un lenguaje de grafos aún no acordado.
- Añadir una tabla aditiva de nodos iniciales por tarea que conserve el JSON del nodo y la posición inicial, con clave única por nodo dentro de la tarea.
- Mapear el modelo, integrar persistencia al flujo existente de creación/consulta de tareas y documentar el contrato para el frontend.
- Probar persistencia y compatibilidad con el formato de grafo actualmente aceptado; aplicar la migración al PostgreSQL real solo después de comprobar el resultado del Step 7.
- No ejecutar grafos ni reportar errores derivados de nodos no evaluados.