---
sessionId: session-261128-132730-1p63
---

# Requirements

### Objetivo
Permitir que los administradores docentes de una clase creen y publiquen tareas manuales o borradores sugeridos por IA según el rendimiento agregado de la clase. El profesor conserva siempre la revisión y aprobación final.

### Alcance funcional
- El estudiante ve la tarea, teoría, grafo inicial y casos de prueba; construye y ejecuta un programa con nodos de bajo código.
- El tutor plantea una pregunta escrita relacionada con el grafo o un error concreto; después de la respuesta del estudiante, ofrece una pista contextual sin entregar la solución completa. No se fija un límite pedagógico de pistas.
- El profesor consulta intentos, ejecuciones erróneas, nodos/categorías con errores, pistas y preguntas/respuestas, además de recomendaciones de clase generadas como apoyo.
- El frontend se desarrolla fuera de este repositorio; el backend documentará los contratos que necesita integrar.

### Fuera de alcance
- Publicar tareas generadas por IA sin aprobación docente.
- Ejecutar código arbitrario o confiar en el navegador para calcular los resultados oficiales y errores.
- Implementar la interfaz visual del editor en este repositorio.

# Technical Design

### Implementación actual
`app/main.py` inicializa `AsyncOpenAI` y lo expone como `app.state.openai_client`; `app/config.py` obtiene `OPENAI_API_KEY`. Los routers `app/routes/classes.py` usan sesiones SQLAlchemy asíncronas y verifican perfil, rol y pertenencia mediante `ClassAdmin`/`ClassEnrollment`. `app/models/classroom.py` contiene los modelos de clases actuales. No hay modelos ni rutas de tareas, intérprete de grafos o tutoría. La referencia de esquema aportada ya describe `tasks`, `student_task_progress`, `task_events`, `student_ai_sessions` y `class_ai_insights`; las migraciones existentes se aplican manualmente.

### Decisiones
- Mantener la coordinación en el API modular existente y separar responsabilidades en servicios de tareas, evaluación, tutoría y analítica; no introducir una cola de trabajos en la primera versión.
- Ejecutar grafos en un intérprete backend restringido a los nodos y operaciones acordados con el frontend, con validación y límites de recursos. Nunca usar `eval`/`exec` para código arbitrario.
- Tratar la evaluación determinista como fuente de verdad de salidas y errores. La IA genera borradores, tutoría y resúmenes; no decide resultados de ejecución ni cifras de informes.
- Usar únicamente señales agregadas de clase para recomendaciones de tareas y limitar el acceso a tareas e informes a administradores de esa clase.

### Cambios propuestos
Mapear las tablas existentes a SQLAlchemy y añadir el estado de borrador/publicación y un campo separado para la teoría de la tarea, con una migración compatible con datos existentes. El servicio de recomendaciones consultará progreso y eventos agregados, validará la respuesta estructurada de IA y guardará un borrador editable. El profesor podrá revisarlo, modificarlo y publicarlo.

El servicio de ejecución validará el JSON del grafo, correrá los casos de prueba de `tasks.test_cases`, devolverá resultados y errores estructurados y persistirá el snapshot/eventos y progreso. La tutoría seguirá un flujo persistente pregunta → respuesta escrita → pista contextual, usando `student_ai_sessions.messages` para el diálogo y eventos para contabilizar solicitudes. Los informes calcularán métricas desde progreso/eventos y usarán IA solo para explicar patrones y sugerir temas.

### Componentes y ubicación
- `app/models/task.py`: modelos para las tablas de tareas, progreso, eventos, sesiones e insights existentes; exportaciones en `app/models/__init__.py`.
- `app/schemas/tasks.py`, `app/routes/tasks.py`: contratos y endpoints para creación/revisión/publicación, tareas del estudiante, ejecución, tutoría e informes.
- `app/services/graph_executor.py`: validación e interpretación restringida del grafo.
- `app/services/task_generation.py`, `app/services/tutor.py`, `app/services/class_analytics.py`: llamadas a IA y agregación desacopladas de los routers.
- `app/main.py`: registro del router de tareas; `migrations/002_task_workflow.sql`: cambios necesarios al esquema existente; `FRONTEND.md`: contratos de integración actualizados.

### Flujo de componentes
El frontend envía el grafo al API; el evaluador devuelve el resultado determinista y lo persiste. El tutor utiliza ese resultado y el diálogo previo para guiar al estudiante. Para docentes, el API agrega eventos y progreso antes de generar recomendaciones o informes.

```mermaid
graph LR
F[Frontend] --> R[Task API]
R --> E[Graph evaluator]
E --> D[(PostgreSQL)]
R --> T[Tutor service]
T --> O[OpenAI]
T --> D
R --> G[Task generator]
G --> O
G --> D
R --> A[Class analytics]
A --> D
A --> O
```

### Riesgos
El formato de nodos, conexiones, ciclos, entradas y salidas debe acordarse con la persona que construye el editor antes de definir el intérprete. La guía de esquema no incluye `theory` ni estado de publicación, por lo que habrá migración. Las pistas ilimitadas requieren controles técnicos contra abuso y seguimiento de costes sin imponer un máximo pedagógico. La IA puede incumplir instrucciones; se debe validar su salida y probar que no incluya soluciones completas. La asignación actual del rol en el registro no demuestra por sí sola que un usuario sea realmente profesor, por lo que la política de roles debe endurecerse antes de producción.

# Testing

### Validaciones
- Probar modelos, migración y contratos con PostgreSQL/SQLAlchemy; conservar datos existentes y valores JSONB.
- Probar autorización: solo administradores de la clase crean/publican tareas y ven informes; solo estudiantes inscritos ejecutan tareas y usan tutoría.
- Probar borradores IA con cliente simulado, edición docente, aprobación y estados de publicación; asegurar que no se publique automáticamente.
- Probar evaluación de grafos válidos e inválidos, casos de prueba, errores vinculados a nodos, límites de ejecución y persistencia de snapshots/eventos/progreso.
- Probar el orden del diálogo de tutoría, persistencia de preguntas y respuestas, pistas posteriores a la respuesta y ausencia de soluciones completas en respuestas simuladas.
- Comprobar que los totales de intentos, errores y pistas se derivan de registros persistidos y que la IA no determina las cifras.
- Actualizar y verificar los ejemplos de `FRONTEND.md`; las pruebas no requerirán credenciales ni llamadas reales a OpenAI.

# Delivery Steps

###   Step 1: Mapear persistencia y definir contratos de tareas y grafos
Los modelos y contratos del backend representan el ciclo de tarea y el formato de ejecución que compartirá con el editor frontend.
- Añadir modelos SQLAlchemy para las tablas de tareas, progreso, eventos, sesiones e insights descritas en el esquema recibido, reutilizando las tablas existentes en vez de recrearlas.
- Definir esquemas de entrada/salida para tarea, teoría, borrador/publicación, snapshot de grafo, salida de ejecución, error y diálogo de tutoría.
- Añadir una migración para la teoría y el estado de publicación de tareas; conservar las tareas ya existentes como publicadas y documentar que la migración es manual.
- Añadir pruebas de serialización JSONB, constraints y compatibilidad de los contratos.

###   Step 2: Añadir creación docente y generación de borradores con IA
Los profesores administradores pueden guardar tareas manuales o revisar, editar y publicar borradores sugeridos por IA.
- Implementar `app/services/task_generation.py` para resumir conceptos y errores agregados de la clase y solicitar una respuesta estructurada a `app.state.openai_client`.
- Añadir endpoints en `app/routes/tasks.py` para crear tareas, solicitar recomendaciones, actualizar borradores y aprobar/publicar.
- Restringir operaciones a profesores administradores de la clase y evitar enviar identificadores personales innecesarios al modelo.
- Probar con cliente OpenAI simulado el borrador, fallos de IA, permisos y aprobación explícita.

###   Step 3: Implementar ejecución restringida y registro de progreso
El API valida y ejecuta los grafos permitidos, devuelve resultados deterministas y guarda los errores del estudiante.
- Implementar `app/services/graph_executor.py` con nodos permitidos, validación de conexiones y límites de recursos; cerrar el contrato de nodos con el frontend.
- Añadir endpoint de ejecución para estudiantes inscritos que aplique los `test_cases` de la tarea al snapshot enviado.
- Guardar snapshot, estado, intentos y eventos con categoría y nodo del error en `student_task_progress` y `task_events`.
- Probar grafos válidos, malformados y límites de ejecución sin ejecutar código arbitrario.

###   Step 4: Añadir tutoría socrática persistente por tarea
Cada pista está precedida por una pregunta escrita y la interacción queda disponible para el estudiante y el informe docente.
- Implementar `app/services/tutor.py` y endpoints de pregunta/respuesta en `app/routes/tasks.py`, usando el grafo actual, los errores y el historial relevante.
- Persistir mensajes en `student_ai_sessions.messages` y registrar solicitudes de pista para poder contar interacciones.
- Indicar al modelo que guíe sin proporcionar la solución completa; validar formato de salida y añadir límites operativos contra abuso sin límite pedagógico de pistas.
- Probar secuencia, persistencia, permisos, historial vacío y respuestas simuladas que intenten revelar la solución.

###   Step 5: Añadir informes docentes y documentación de integración
Los administradores ven métricas verificables por estudiante y recomendaciones de clase, y el frontend dispone de contratos actualizados.
- Implementar `app/services/class_analytics.py` y endpoints de informe para agregar intentos, errores, nodos fallidos, pistas y preguntas/respuestas.
- Usar IA solo para resumir patrones y recomendar conceptos/tareas; derivar las cifras directamente de eventos y progreso persistidos.
- Actualizar `FRONTEND.md` con flujos, payloads, respuestas, errores y contrato de ejecución del editor de grafos.
- Probar autorización, clases sin actividad, agregados por estudiante y exactitud de los conteos; incluir las rutas en OpenAPI.