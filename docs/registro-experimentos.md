# Registro de experimentos

Qué probé, qué esperaba, qué pasó y qué decidí, en orden y con los números que tengo. Incluye lo que salió mal. Es un registro de trabajo, largo a propósito: **si solo vas a leer una página, lee [Lo que aprendí](hallazgos.md)**.

Cada entrada termina con una línea de **virtud** (lo que me dejó) y otra de **coste** (lo que sigue mal o lo que me costó). Los números salen de mi base de datos, de los CSV del repo y de los scripts; cuando un número no se puede reproducir desde el repo, lo digo. Las fechas son de 2026. Las entradas antiguas no se reescriben: si algo resultó estar mal, llevan una nota de corrección.

- [La hipótesis frente a los datos históricos](#la-hipótesis-frente-a-los-datos-históricos)
- [El hueco del segundo modelo (sep)](#el-hueco-del-segundo-modelo-sep)
- [Las citas: protocolo 1 frente a protocolo 2 (oct)](#las-citas-protocolo-1-frente-a-protocolo-2-oct)
- [El Auditor v1 daba un veredicto y era ruido (oct)](#el-auditor-v1-daba-un-veredicto-y-era-ruido-oct)
- [El dashboard enseñaba el veredicto equivocado](#el-dashboard-enseñaba-el-veredicto-equivocado)
- [Dos tesis sobre el mismo score (oct-nov)](#dos-tesis-sobre-el-mismo-score-oct-nov)
- [Un auditor de dos partes: prueba sintética (oct)](#un-auditor-de-dos-partes-prueba-sintética-oct)
- [El Auditor v2 en producción (7 nov)](#el-auditor-v2-en-producción-7-nov)
- [El veredicto cambia al re-analizar](#el-veredicto-cambia-al-re-analizar)
- [Robustez, copias y alertas (sep-nov)](#robustez-copias-y-alertas-sep-nov)
- [Fallos de datos y de concurrencia](#fallos-de-datos-y-de-concurrencia)
- [Un fallo en el score de aceleración, encontrado al documentar el código (7 nov)](#un-fallo-en-el-score-de-aceleración-encontrado-al-documentar-el-código-7-nov)
- [Etiquetar a mano lo que marca el Auditor (13 nov)](#etiquetar-a-mano-lo-que-marca-el-auditor-13-nov)
- [Backtest de las ideas de la literatura (16 nov)](#backtest-de-las-ideas-de-la-literatura-16-nov)
- [Nemotron como tercer auditor: una prueba (16 nov)](#nemotron-como-tercer-auditor-una-prueba-16-nov)
- [Errores plantados: cuántos errores se le escapan al sello (17 nov)](#errores-plantados-cuántos-errores-se-le-escapan-al-sello-17-nov)
- [Cobertura: pedirle al Auditor todas las frases (17 nov)](#cobertura-pedirle-al-auditor-todas-las-frases-17-nov)
- [Otros lectores para las mismas etiquetas, y qué dice la literatura (27 nov)](#otros-lectores-para-las-mismas-etiquetas-y-qué-dice-la-literatura-27-nov)
- [El 10-Q nuevo pisaba al anterior (22 dic)](#el-10-q-nuevo-pisaba-al-anterior-22-dic)
- [Trimestres que se borraban entre sí (23 dic)](#trimestres-que-se-borraban-entre-sí-23-dic)
- [Lo que todavía no sé](#lo-que-todavía-no-sé)

---

## La hipótesis frente a los datos históricos

**Qué probé.** La idea original: cuando varios directivos de una small cap compran a la vez, es una señal temprana. Antes de construir la parte de modelos de lenguaje, quise saber si la señal sola ya funcionaba. Busqué todos los clusters de compras (3 o más insiders en 60 días) en mi histórico (`descubrir_clusters_historicos.py`), reconstruí la capitalización de cada empresa *en ese momento* para quedarme solo con las que eran de verdad small caps (`validacion_historica.py`) y medí su retorno frente al Russell 2000 (`backtest_rendimiento.py`).

**Qué esperaba.** Que la señal batiera al índice, con alguna holgura.

**Qué pasó.**

- De 4.305 clusters, solo pude validar **274**: 218 ya eran de otro tamaño, 415 no tenían precio histórico en Yahoo y 3.398 no tenían el dato de acciones en circulación de esa fecha. Me quedé con el 6 % de lo que encontré, y sesgado hacia empresas que siguen cotizando.
- Con esos 274 hice un análisis exploratorio que apuntaba en la misma dirección (exceso de retorno mediano negativo a 12 y 24 meses frente al IWM, y la mayoría de eventos por debajo del índice). **No conservo el script ni los resultados, así que no publico cifras: no las puedo reproducir.** `backtest_rendimiento.py` está pensado para esa pregunta pero solo escribe su resumen en el log.
- Recall sobre ganadoras (`validacion_recall_ganadoras.py`, `resultados_test_ganadoras.csv`): de 141 empresas que multiplicaron por 3 o más desde su mínimo como small cap, 86 (61 %) habían mostrado el cluster antes. Suena bien y no demuestra nada: no hay grupo de control, las ganadoras se eligen mirando el resultado y solo cuentan las que siguen vivas.
- Después medí si el veredicto del agente discriminaba (`backtest_capa3.py`, con la empresa anonimizada y los años enmascarados, con una versión anterior del Detective). En 57 casos (`resultados_ciego_mixtos.csv`): 46 `NADA_INTERESANTE`, 10 `INTERESANTE`, 1 `MUY_INTERESANTE`. El exceso mediano a 12 meses fue de -18 % en los dos grupos grandes: el veredicto no distinguía. En otra prueba con 4 empresas que acabaron subiendo mucho (`resultados_ciego_ganadoras.csv`), el agente dio `NADA_INTERESANTE` a las cuatro.

**Qué decidí.** Quitar de mi vocabulario la palabra «validado». Una versión de la descripción del repositorio decía «Validado contra 274 casos históricos frente al Russell 2000», y era engañosa: la validación no mostró que bate al índice. Pasé el proyecto de «detecta pre-explosivas» a «herramienta de investigación» y dejé de prometer nada sobre rentabilidad.

**Virtud.** Tengo la pregunta de fondo medida con sus límites en vez de una frase de marketing, y el resto del trabajo (calidad del análisis, verificabilidad) se justifica por sí mismo sin necesitar que la señal gane.

**Coste.** No tengo una respuesta a si la señal sirve. Las muestras son pequeñas, con sesgo de supervivencia, concentradas en 2022–2025 y con un mercado común. Y el mejor número que tengo (el del análisis exploratorio) no es reproducible desde el repo.

---

## El hueco del segundo modelo (sep)

**Qué probé.** Los dos Detectives ciegos necesitaban dos modelos de familias distintas. Claude era uno; para el otro quería uno gratuito. Pasé por Groq con Llama 3.3 70B, luego GPT-OSS 120B (Llama dejó de estar accesible), luego OpenRouter con Nemotron (commits del 21 al 25 de septiembre).

**Qué esperaba.** Un modelo gratuito que diera JSON válido y citas reales casi siempre.

**Qué pasó.** Nemotron fallaba con JSON roto y con 429/503 del proveedor (y en una pasada real un 503 suelto y un JSON mal formado sacaron a dos modelos y 6 de 10 empresas quedaron sin analizar). Hice una prueba con 7 empresas, las que peor le habían ido, comparando candidatos (el script de la prueba no está en el repo):

| Modelo | JSON válido | Citas verificadas | Análisis con alucinación |
|---|---|---|---|
| Llama 4 Scout | 7 de 7 | 39 % | 4 de 7 |
| Nemotron (de pago, como control) | 6 de 7 | 66 % | 1 de 7 |
| Kimi K2 | 7 de 7 | 74 % | 0 de 7 |

Entre los gratuitos de OpenRouter, Gemma estaba saturado (429 constante), Qwen formateaba bien pero no analizaba (0 % de citas) y otro ya no existía.

**Qué decidí.** Sustituir el hueco por **Claude Haiku 4.5** (commit del 28 de septiembre), de pago pero a céntimos por llamada y fiable. Sin proveedores nuevos que mantener. También cambié la política del orquestador: un modelo ya no se retira por un fallo suelto sino tras 3 seguidos.

**Virtud.** El segundo modelo dejó de ser el eslabón débil. Y la prueba me enseñó que «JSON válido» no es «buen análisis»: Llama formateaba perfecto y alucinaba más de la mitad.

**Coste.** Ya no es gratis (unos 2 céntimos por llamada de Claude), la prueba fue de 7 casos, y Claude no estaba en esa tabla: Kimi K2 fue el mejor de los candidatos probados, pero implicaba otro proveedor y dejaba de ser gratis al acabarse el crédito. Elegí Claude porque ya lo usaba, sin otra clave ni otro proveedor que mantener, no porque lo hubiera ganado en una comparación directa.

---

## Las citas: protocolo 1 frente a protocolo 2 (oct)

**Qué probé.** El verificador exigía que cada cita fuera una subcadena exacta del texto y marcaba `ALUCINACION` por debajo del 50 %. El prompt pedía citar «literalmente» y a la vez «responde en español».

**Qué esperaba.** Que las marcas señalaran modelos que se inventan datos.

**Qué pasó.** Con el protocolo 1 quedaban marcados 10 de 21 análisis de Claude (48 %) y 20 de 51 de Gemini (39 %). Al leer a mano las citas «fallidas», la mayoría no eran inventadas: eran traducciones al español, fragmentos unidos con `...`, guiones distintos, líneas de la lista de insiders (que no están en el MD&A) o filas de tabla recompuestas. Cambié el prompt (cita en inglés, traducción aparte, sin `...`) y el verificador (categorías: exacta, sin puntuación, fragmentos, insiders, editada, tabla, y las que no cuentan: parafraseada, traducida, score del sistema, sin soporte). Hoy, con el protocolo 2: 0 marcados de 31 análisis por modelo, 96 % de citas con soporte en los dos.

Para separar qué parte era del verificador y qué parte del prompt, volví a puntuar con el verificador nuevo las respuestas del prompt viejo (10 de Claude y 7 de Gemini), sin llamar a ningún modelo: Claude pasó de 6 de 10 marcados a 1 de 10; Gemini se quedó en 2 de 7. Es decir, en Claude casi toda la mejora es medir mejor; en Gemini, el prompt.

**Qué decidí.** Enseñar los dos porcentajes (literal estricto y con soporte) para no hacerme trampas: la regla nueva es más generosa, y la única cifra comparable sin truco es la de citas literales (47 % a 56 % en Claude, 50 % a 65 % en Gemini).

**Virtud.** Un verificador que entiende la forma real en que se cita, y una medida honesta de cuánto fue mejora y cuánto fue aflojar la vara. Detalle y consultas en [evaluacion-citas.md](evaluacion-citas.md).

**Coste.** El verificador comprueba que la evidencia **existe**, no que la interpretación sea correcta. Una cita real con una explicación inventada pasa, y es la razón de que exista el Auditor. Además, las categorías `editada` y `tabla` son indulgentes a propósito y podrían dar por buena una cita que no lo es. Las muestras son pequeñas y los dos protocolos no están emparejados (otras empresas, otras fechas).

---

## El Auditor v1 daba un veredicto y era ruido (oct)

**Qué probé.** La primera idea de «segunda mirada»: un modelo lee la tesis del Detective y da su propio veredicto, diciendo si mejora, confirma o empeora el del Detective.

**Qué esperaba.** Que a veces confirmara, a veces corrigiera, y que su desacuerdo fuera informativo.

**Qué pasó.** Declaraba que empeoraba el veredicto casi siempre, y la realidad era menos extrema, pero igualmente mala. De las **130 auditorías v1** que hay en la base (las otras filas de la tabla `auditorias` son 168 análisis de Detective y 106 filas de score), el Auditor **declaró** `EMPEORA` en 96 (74 %), `CONFIRMA` en 22 (17 %) y `MEJORA` en 12 (9 %); por modelo, `EMPEORA` en 37 de 37 de Claude, 41 de 65 de Gemini y 18 de 28 del modelo del hueco antiguo. Pero esa etiqueta exagera: al emparejar cada auditoría con el análisis que auditaba y comparar los veredictos reales, el del Auditor fue **más bajo solo en 59 (45 %)**, igual en 47 (36 %) y más alto en 2 (el resto implica una `ALUCINACION`). Lo declarado (74 %) y lo real (45 %) difieren, y el hecho de que difieran ya es un hallazgo: la etiqueta que da el modelo no refleja lo que hace.

Para separar si los análisis de Gemini eran peores o si Claude, como auditor, empeora todo, hice que Claude auditara también sus **propios** análisis (`experimento_auditor.py`, `resultados_experimento_auditor.csv`, 24 empresas): **declaró `EMPEORA` y «la tesis no se sostiene» en 24 de 24**, aunque su veredicto fue más bajo en 16 e igual en 8. Un auditor que dice siempre que la tesis falla no discrimina. Con el protocolo 2, el Auditor de Claude (que revisa a Gemini) declaró `EMPEORA` en 31 de 31.

Intenté arreglarlo con el prompt (una tarea 3, de «fortalezas infravaloradas») y **no funcionó**: el sesgo siguió. Más tarde, otra causa: el Auditor no recibía los datos estructurados (compras de insiders, capitalización, scores) que el Detective sí cita, así que cualquier cifra que viniera de ahí le parecía inventada. Eso explica parte de su pesimismo, no todo.

**Qué decidí.** No seguir afinando el prompt. El problema era la tarea, no la redacción: un modelo no da un juicio global estable sobre el análisis de otro. La respuesta fue cambiar la tarea ([prototipo](#un-auditor-de-dos-partes-prueba-sintética-oct) y [producción](#el-auditor-v2-en-producción-7-nov)).

**Virtud.** Un fallo medido, con un experimento que separa dos explicaciones (la de que los análisis fueran malos y la de que el auditor sesga), en lugar de una intuición.

**Coste.** Mientras estuvo en producción, ese Auditor tapó el veredicto de los Detectives ([lo cuento aquí](#el-dashboard-enseñaba-el-veredicto-equivocado)) y gastó cuota de Gemini en un resultado inútil. Las 130 auditorías v1 siguen en la base como histórico. Y un recordatorio sobre mí mismo: durante un tiempo hablé de «4 de cada 5» sin haber comparado los veredictos reales; la etiqueta declarada (74 %) y la comparación real (45 %) cuentan historias distintas, y tendría que haber mirado las dos desde el principio.

---

## El dashboard enseñaba el veredicto equivocado

**Qué probé.** Mirar qué veredicto veía yo en la lista de candidatas.

**Qué esperaba.** El de los Detectives.

**Qué pasó.** El dashboard enseñaba «el último veredicto guardado». Como el Auditor guarda su fila después de los Detectives, en **39 de las 55 empresas** lo que se veía era el del Auditor, que empeoraba el del Detective casi siempre. Con ese criterio salía 1 de 55 empresas `MUY_INTERESANTE`; con los votos de los Detectives son 18 de 55 (las dos cifras, medidas de nuevo el 7-nov sobre la base).

**Qué decidí.** El veredicto de una empresa son los votos de sus Detectives (`votos.py`, con sus tests). La lista se ordena por el mejor voto, y el desacuerdo entre los dos modelos se ve en dos columnas. El Auditor queda como nota aparte.

**Virtud.** Un bug de diseño, no de código, que solo se vio al comparar lo que el sistema mostraba con lo que decían sus partes. Ahora el criterio está escrito y probado.

**Coste.** Estuve usando el dashboard con ese sesgo sin darme cuenta, y distorsionó mi lectura real de las candidatas durante semanas.

---

## Dos tesis sobre el mismo score (oct-nov)

**Qué probé.** La Capa 2 premia estar cerca de mínimos de 52 semanas. Un análisis exploratorio sobre los 274 eventos históricos mostró una relación positiva débil entre la posición en el rango y el retorno posterior (a 12 meses no resistía la corrección por pruebas múltiples, a 24 sí), y que lo peor era el tercio pegado a mínimos. La literatura (George y Hwang, 2004) apunta en la misma dirección.

**Qué esperaba.** Una pista para mejorar el score, o un resultado nulo.

**Qué pasó.** Una pista débil, mirada después de ver los datos, con muestra pequeña y sesgo de supervivencia: una **hipótesis**, no un resultado. Y una pega con casos sueltos: las dos grandes subidas de la prueba ciega (OUST y MARA) estaban cerca de mínimos, lo que cuadra con la V1 y no con la V2. Con 4 casos no prueba nada, y justamente por eso no quise elegir bando mirando ejemplos.

**Qué decidí.** No cambiar el score en producción. Abrir la rama [`tesis-v2`](https://github.com/Guille6520/SmallcapHunter/tree/tesis-v2) con la tesis contraria (premiar máximos, espejo exacto de la V1, sin ajustar tramos a los datos), **pre-registrada** antes de ver resultados (el hash del commit es el sello de fecha), con un control (V0, sin posición) y los criterios de qué contaría como evidencia a favor o en contra. Cada pasada guarda una instantánea de qué empresas marca cada tesis.

**Qué pasó después.** La primera instantánea (3-nov): 26 candidatas en V1, 11 en V2 y 4 en las dos. Son tesis distintas, no una mejora medida. Ojo: es anterior a la corrección del score de aceleración del [7 de noviembre](#un-fallo-en-el-score-de-aceleración-encontrado-al-documentar-el-código-7-nov), así que hay que repetirla.

**Virtud.** Una forma de no engañarme: la hipótesis y los criterios están fijados antes de mirar nada, y el desenlace más probable (no concluyente) está escrito de antemano.

**Coste.** Poca potencia: con unas decenas de candidatas por brazo solo se verían diferencias enormes, y no se espera concluir en 12 meses. Es una inversión de tiempo sin garantía de respuesta. Los resultados por empresa no se publican.

---

## Un auditor de dos partes: prueba sintética (oct)

**Qué probé.** Cambiar la tarea. En vez de pedir un juicio global, dividir el Auditor en dos partes (prototipo en `pruebas_auditor/`, carpeta fuera de git por llevar texto de la SEC): (A) un programa saca cada cifra de la tesis y comprueba que aparezca en el texto original; (B) un modelo revisa afirmación por afirmación con una cita literal, que luego verifica el verificador de citas.

Para medirlo preparé 20 análisis reales y a 10 les cambié a mano **una cifra** por otra falsa. Un buen auditor protesta mucho más en los 10 alterados que en los 10 limpios.

**Qué esperaba.** Que el modelo hiciera la mayor parte del trabajo.

**Qué pasó.**

| | Detecta la cifra falsa | Falsas alarmas |
|---|---|---|
| Auditor v1 (opinión global) | no distingue: «empeora» siempre | |
| Solo código, primera versión | 10 de 10 | 3 de 10 |
| Solo código, con los datos estructurados del Detective | 10 de 10 | 2 de 10 |
| Código y modelo (Claude Haiku) | 9 de 9 con respuesta válida (una se perdió por JSON roto) | 1 de 10 |

Las dos rondas costaron unos 0,56 $; cada auditoría sale a unos 1,4 céntimos, más barata que la de la v1 (2,2). Comparé qué modelo audita mejor en estas pruebas: **no encontré diferencias que sobrevivan a un tamaño así** (10 por grupo: una diferencia de 1 o 2 casos es ruido; no conservo en el repo los números de esa comparación). La parte de código es la que hace el trabajo, y con esa estructura la elección del modelo importa mucho menos, porque su salida se puede comprobar.

Una de las «falsas alarmas» **no lo era**. En ADTN la tesis decía «$512K del CFO»; lo comprobé en la base y el CFO compró 99.323 $ en total. El Detective se había equivocado y el modelo, con los datos delante, lo pilló. En IBIO señaló «$600k+» frente a unos 223.000 $ reales, aunque ahí su cita no era literal y no cuenta oficialmente.

Sobre análisis reales la cosa fue menos limpia: con el comprobador de producción (7-nov), sobre los 85 análisis más recientes (el último de cada modelo en cada empresa), marcó alguna cifra en 18 (21 %), 22 cifras en total. Y no por igual: 16 de 32 análisis de Claude (50 %) frente a 2 de 53 de Gemini (4 %), porque Claude escribe muchas más cifras derivadas (sumas de compras de insiders, porcentajes de crecimiento). Aún tengo que revisar a mano cuántas son errores y cuántas cálculos legítimos.

**Qué decidí.** Integrarlo ([Auditor v2](#el-auditor-v2-en-producción-7-nov)).

**Virtud.** El modelo propone y el código comprueba: una cita inventada no cuenta, y una cifra marcada solo se absuelve si el modelo enseña un cálculo cuyos operandos están de verdad en el texto. Barato, y encontró un error real que nadie había visto.

**Coste.** Mi prueba sintética favorece al código: la cifra cambiada es justo el error que el código detecta, y los fallos reales de un Detective suelen ser más sutiles (una causa mal atribuida, un riesgo omitido). No mide lo que sí aportaría un modelo. En los hallazgos de contenido el modelo es ruidoso: en una ronda detectó que SSII decía tener la aprobación de la FDA cuando el texto decía que estaba en trámite, y en la siguiente ronda no. Y el 7 % de las afirmaciones que da por «respaldadas» llevaban una cita que no existía (el verificador las pilla, que es justo lo que el Auditor v1 no podía ver). También: Haiku rompía el JSON cuando la cita llevaba comillas dobles (1 de 20); lo resolví pidiéndole comillas simples y reintentando.

---

## El Auditor v2 en producción (7 nov)

> **Corrección (22 dic).** 6 de los 50 sellos que llegó a haber en noviembre (OI, OFLX y ASPS, los dos modelos) se comprobaron contra un 10-Q posterior al que leyó el Detective ([qué pasó](#el-10-q-nuevo-pisaba-al-anterior-22-dic)). No valen.

**Qué probé.** Llevar el prototipo a producción (`auditor.py`, `verificaciones.py`, `verificacion_cifras.py`), con una tabla propia (`verificaciones`) en vez de `auditorias`: allí un `veredicto` nulo es una fila de score que el scorer borra y reescribe, y uno no nulo es un análisis que cuentan el dashboard, la API y el orquestador. Cruzado (Claude audita a Gemini y viceversa) y **encendido por defecto**, con un interruptor (`auditor_activo`) para apagarlo sin tocar código. Había dejado el Auditor v1 apagado por defecto mientras decidía qué hacer con él, y lo reconsideré: la segunda mirada es parte de la idea del proyecto (no fiarse de un solo modelo), así que el v2 nace encendido.

**Qué esperaba.** Sellos creíbles: `VERIFICADO` o `CON_AVISOS`, con el detalle de qué falló.

**Qué pasó en la primera prueba real** (3 empresas, 6 sellos, unos 3,5 céntimos de Claude): **4 `VERIFICADO` y 2 `CON_AVISOS`**.

- ASPS: la tesis decía «proveedor único» frente a «one of only a few providers» en el texto. Aviso legítimo.
- BFS: la tesis decía «ocupación similar a Twinbrook» con una cita de 64,2 % que solo es de Hampden. Dudoso, **posible falsa alarma**: no sé si es un error del Detective o una pedantería del Auditor.

**Qué decidí.** Dejarlo encendido y medir con datos reales, sin presentar los 6 sellos como una evaluación.

**Virtud.** El Auditor pasó de dar una opinión ruidosa a dar un resultado que se puede comprobar: el sello dice cuánto fiarse de cada análisis sin cambiar el veredicto.

**Qué pasó después (la tarde del mismo día).** Verifiqué otras 15 empresas con el mismo Auditor (27 sellos más, sin avisos de Telegram para no saturarme, unos 15 céntimos de Claude): en total, **33 sellos en 18 empresas, 21 `VERIFICADO` y 12 `CON_AVISOS`**. Los avisos no se reparten igual: salen en 10 de 15 análisis de Claude y en 2 de 18 de Gemini, que casa con que el comprobador de cifras marque 16 de 32 análisis de Claude y 2 de 53 de Gemini (Claude escribe muchas más cifras derivadas). Y por tipo: 6 avisos son cifras y **14 son afirmaciones que el modelo da por contradichas** por el texto, con una cita real. Esa segunda clase es justo donde el modelo opina, y no he revisado a mano cuántas son errores del Detective y cuántas pedantería del Auditor.

**Coste.** Solo 33 sellos (y, tras [corregir el score](#un-fallo-en-el-score-de-aceleración-encontrado-al-documentar-el-código-7-nov), 13 análisis por verificar en las 8 empresas que siguen siendo candidatas). Falta medir las falsas alarmas a escala con las 22 cifras que hoy marca el código, etiquetadas a mano. Y el sello **no mira las afirmaciones sin respaldo ni las citas falsas del propio Auditor**: de los 21 `VERIFICADO`, 9 tienen alguna afirmación sin respaldo y 7 alguna «respaldada» con una cita que no se verifica (en ASPS, un análisis tenía 3 de 6 sin respaldo y solo lo marcó una contradicción). Además el comprobador de cifras es permisivo: en los textos de tres empresas, entre 77 y 79 de los enteros del 5 al 100 aparecen en el documento, así que un porcentaje inventado suele pasar. Decisión abierta. Si el sello da avisos de más, perderá credibilidad.

---

## El veredicto cambia al re-analizar

**Qué probé.** Mirar qué pasa cuando el mismo modelo analiza la misma empresa dos veces. Los cambios entre pasadas (`cambios.py`) lo hicieron visible: en 30 días hubo 18 cambios de veredicto.

**Qué esperaba.** Pequeñas variaciones.

**Qué pasó.** ADTN pasó, en los dos modelos a la vez, de `INTERESANTE` (14-oct, protocolo 1) a `MUY_INTERESANTE` (15-oct, protocolo 2) y de vuelta a `INTERESANTE` (3-nov). Mirando todo lo que hay en la base: de 49 pares de análisis consecutivos de la misma empresa por el mismo modelo, el veredicto cambió en **27 (55 %)**. Con el mismo protocolo en ambos (2 contra 2) fueron 4 de 8; con el protocolo 1 contra el 1, 12 de 21; del 1 al 2, 11 de 20.

**Qué decidí.** Aceptarlo y no maquillarlo: es la razón de tener dos votos y de enseñar el desacuerdo en vez de promediarlo.

**Virtud.** Saber que el veredicto de un solo análisis no es una medida estable, antes de que alguien (yo) se ponga a confiar en un `MUY_INTERESANTE` suelto.

**Coste.** Entre dos análisis pueden haber entrado datos nuevos (un Form 4, un 8-K) o haber cambiado el protocolo, y no separé esas causas del ruido del modelo. Con 8 pares del mismo protocolo, no hay muestra para decir cuánto es ruido puro. Y el sello del Auditor no arregla esto.

---

## Robustez, copias y alertas (sep-nov)

**Qué probé.** Dejar el orquestador corriendo solo cada 48 h y ver cómo falla.

**Qué pasó, y qué hice.**

- Modelos retirados por un fallo suelto: ahora hace falta que fallen 3 seguidos (25-sep).
- El JSON de Claude salía cortado en el Auditor: el registro de tokens (`llm_calls`, 14-oct) mostró que `tokens_salida` era igual al máximo en todas las llamadas fallidas. No era el modelo: era `max_tokens` (2.000, luego 4.000 y hoy 8.000). Los 429 de cuota ya no agotan los reintentos.
- Errores clasificados por tipo (cuota, saturado, timeout, JSON roto, JSON cortado), alertas por Telegram cuando el sistema se degrada, y control de la cuota gratuita de Gemini (20 llamadas al día contadas desde `llm_calls`; la pasada se recorta a lo que cabe).
- Tiempos máximos por paso, un daemon que sobrevive a una excepción, Telegram escapado, una API que valida los modelos, lo ya pagado no se pierde si falla una llamada posterior y un veredicto ausente o inválido se descarta en vez de rellenarse con un `INTERESANTE` inventado.
- Mis scripts de ingesta se tragan los errores por empresa y terminan con código 0 aunque no traigan nada, así que no me fío de lo que digan: ahora se mide la edad del dato más nuevo de cada fuente y se avisa si pasa de un umbral (Form 4: 130 días porque llegan por trimestres; mercado: 7; 8-K: 21; 13D/G: 45; 10-Q: 140).
- **Copia de seguridad verificada** (`backup_db.py`): `pg_dump` más lectura de vuelta con `pg_restore --list`, rota las últimas 7. La restauré en una base temporal y los recuentos coincidían (filas de `auditorias` 404, transacciones de insiders 3.573.059, empresas 11.251, llamadas a modelos 273). Lo único irreemplazable es lo que está en Postgres: los análisis pagados.
- **Docker Compose** (base, API y dashboard). El orquestador se queda fuera a propósito.

**Virtud.** Cada una de estas cosas salió de un fallo real y medido, no de una lista de buenas prácticas.

**Coste.** Más código que mantener y más superficie que probar (330 tests). Y un fallo que solo vi al revisarlo todo antes de publicar: `backup_db.py` buscaba el contenedor `smallcap_hunter_db` (el del arranque manual), y con Docker Compose el contenedor se llama distinto, así que la copia automática no habría encontrado la base. Ahora el nombre se configura con `DB_CONTAINER`.

---

## Fallos de datos y de concurrencia

Cosas que salieron del `git log` y que no eran de modelos:

- **Condición de carrera en el grafo de LangGraph** (21-sep). Los dos nodos Detective corren en paralelo y compartían una conexión de psycopg2, es decir, una transacción. Si un nodo fallaba y hacía `rollback`, borraba en silencio el `INSERT` todavía no confirmado del otro, que además ya había mandado el aviso de Telegram como si se hubiera guardado. Ahora cada nodo abre su propia conexión.
- **La SEC movió un archivo** (24-sep). El ZIP de Form 4 del segundo trimestre de 2026 cambió de ruta sin redirección y `loader_backfill.py` recibía un 404 y daba el trimestre por inexistente: en la base no había ninguna compra de insiders posterior al 31 de marzo. Ahora prueba las dos rutas.
- **Yahoo bloqueaba mi cliente** (24-sep). La versión antigua de yfinance recibía 429; actualicé a la 1.7.0, que imita a un navegador, y corté el lote ante una racha de rate-limit.
- **El cluster tenía que ser reciente** (24-sep). La Capa 1 y la 2 aceptaban un cluster de hace años: empresas con compras antiguas aparecían como candidatas de hoy. Al exigir recencia, salieron de la lista, entre otras, nuestra única `MUY_INTERESANTE` de entonces, ENOV.

**Virtud.** Los cuatro se encontraron porque comparé lo que el sistema decía con lo que había en los datos.

**Coste.** El de la carrera estuvo ahí, silencioso, hasta que lo encontré leyendo el código. El de la SEC pudo haber dejado meses sin compras nuevas sin que nadie se enterase: de ahí las alertas de ingesta parada.

---

## Un fallo en el score de aceleración, encontrado al documentar el código (7 nov)

> **Corrección (23 dic).** Aquí arreglé cómo lee el score las etiquetas, pero no la causa: por esas mismas etiquetas, unos trimestres [borraban a otros en la base](#trimestres-que-se-borraban-entre-sí-23-dic). Las 17 candidatas de esta entrada salieron de series con huecos.

**Qué probé.** Documentar todo el código línea a línea para poder defender cada línea. Al llegar a `scorer_capa2.py`, un recorrido por `score_temporal` terminó en una pregunta incómoda: ¿de dónde sale la etiqueta de año y trimestre de cada dato?

**Qué esperaba.** Que dos trimestres con etiquetas consecutivas lo fueran de verdad. El score de aceleración solo debía calcular la tasa de crecimiento entre trimestres adyacentes.

**Qué pasó.** No era así. `anio_fiscal` y `trimestre` vienen del último informe que menciona cada periodo (en `enriquecedor_xbrl.py` gana la reexpresión más reciente, una decisión de julio pensada para los valores), y una cifra del año anterior que reaparece como comparativa queda con la etiqueta del año nuevo. En BFS, el cierre del 30-jun-2024 figuraba como 2025 Q2 y el del 30-sep-2025 como 2025 Q3: «consecutivos» con 15 meses de por medio. Midiendo la serie que ve el scorer en las 106 empresas puntuadas, 80 de 435 pares «consecutivos» distaban unos 455 días, en 78 de ellas.

Mi primera reacción tuvo un tropiezo, y lo cuento. Recordaba haber decidido tolerar huecos de unos 15 meses porque las small caps presentan tarde, y por eso al principio dudé de que fuera un fallo. Busqué en los archivos de julio y dicen lo contrario: la auditoría de entonces lista como problema que `score_temporal` empalma trimestres no consecutivos («con huecos grandes la aceleración medida es ficción»), y el test de julio exige saltarse esos pares. Lo que sí se decidió a propósito fue usar el año y trimestre fiscales de la SEC (por los años fiscales distintos); el efecto sobre las etiquetas no se había previsto. Y los retrasos al presentar no lo explican: la fecha de cierre del periodo no cambia aunque el informe llegue tarde.

**Qué decidí.** Decidir la adyacencia con la fecha de cierre (entre 70 y 115 días, para tolerar los calendarios de 52 y 53 semanas) y ordenar también las series de márgenes y de caja por esa fecha. No toco los datos de la base ni las etiquetas fiscales, solo cómo las lee el score. Antes de reescribir los scores hice una copia de seguridad verificada.

**Resultado.** El sub-score de aceleración cambia en 32 de las 106 empresas (más 3 por el orden de la serie de márgenes). Las candidatas (score ≥ 25) pasan de 27 a 17: 10 bajan y ninguna sube. En las 33 empresas con score distinto, 18 bajan de score y 6 suben, sin cruzar el 25.

**Virtud.** Un fallo del núcleo del proyecto encontrado por leer el código despacio, no por una métrica, y corregido con un test que falla de verdad si vuelve a ocurrir (lo comprobé deshaciendo el arreglo a propósito). El test que había solo exigía que el resultado fuera un entero: los 327 tests no lo habrían pillado.

**Coste.** Todo lo que medí antes sobre la lista de candidatas, incluida la primera instantánea de las tesis V1 y V2, viene del score antiguo y hay que repetirlo. Las 10 empresas que dejan de ser candidatas ya tienen análisis guardados (y algunas, sellos), pero no se analizarán más hasta que vuelvan a pasar el corte. Y la corrección responde a una pregunta (¿son consecutivos?) sin tocar otra más de fondo: si este score, tal como está diseñado, es una buena forma de elegir empresas. Eso es lo siguiente.

---

## Etiquetar a mano lo que marca el Auditor (13 nov)

> **Corrección (22 dic).** Tres de las cifras que aquí cuento como error y una de las afirmaciones **eran correctas**: las comprobé contra el 10-Q del trimestre siguiente, porque el sistema lo había guardado encima del que leyó el Detective ([qué pasó](#el-10-q-nuevo-pisaba-al-anterior-22-dic)). Corregido: **8 de 15 cifras (53 %; 30–75 %)** y **14 de 24 afirmaciones (58 %; 39–76 %)**. Tampoco es cierto que ninguna cifra marcada estuviera tal cual en su documento. El texto de abajo queda como lo escribí.

**Qué probé.** Etiquetar a mano 50 casos que el Auditor v2 ya había marcado: 26 cifras que el código no encontró en el texto y 24 afirmaciones que el modelo dio por contradichas. Para cada cifra, con los datos de la base delante (compras sumadas por persona, trimestres con su fecha), elegí entre «el Detective se equivocó», «es correcta, sale de calcular con los datos», «es correcta, está tal cual» o «no puedo decidirlo». Para cada afirmación: contradicción real, pedantería, el Auditor se equivocó, el Detective no dijo eso, o no sé.

**Qué esperaba.** Que una parte importante de las alarmas fueran falsas, como en el Auditor v1. No tenía una hipótesis más precisa.

**Qué pasó.**
- **Afirmaciones:** de 24, 15 eran contradicciones reales (62 %), 8 eran fallos del Auditor y 1 una pedantería. Varios de los 8 fallos del Auditor son sobre cifras y fechas (importe de las compras, periodo en que ocurrieron, posición frente a mínimos de 52 semanas).
- **Cifras:** de 26, 11 eran errores del Detective, 4 cálculos correctos y 11 no pude decidirlas. Entre las 15 decididas, 73 % eran errores reales. Ninguna estaba tal cual en los datos, así que el verificador no marcó cifras que estuvieran escritas.
- Los números pequeños pesan: con 24 y 15 casos, los intervalos aproximados son 43–79 % y 48–89 %.
- Al revisar las cifras encontré un fallo en el propio verificador: `$3.2M` y `$4M` no se comprobaban nunca (se leían como 3,2 y 4, y el filtro ignora lo menor de 5), y las marcadas se mostraban sin su K o M. Lo corregí con tests; no cambia la cifra del 73 %, que se midió antes.

**Qué decidí.** Contar la cifra con su límite: lo medido es la precisión de las alarmas, no cuánto se le escapa al sello. El siguiente paso es etiquetar 30 análisis completos, `VERIFICADO` incluidos.

**Virtud.** Por primera vez el sello tiene una cifra de acierto hecha contra juicio humano.

**Coste.** Un solo etiquetador, casos elegidos entre los ya marcados, 11 cifras sin decidir (si yo no puedo decidirlas con los datos delante, el sello solo sirve si enseña de dónde sale cada cifra) y la mayoría de cifras son de Claude.

---

## Backtest de las ideas de la literatura (16 nov)

> **Repetido (23 dic).** Los ingresos y las acciones en circulación de esta prueba salieron de la base cuando [le faltaban trimestres](#trimestres-que-se-borraban-entre-sí-23-dic). La he repetido con el mismo script, las mismas reglas y los mismos precios. Abajo están las cifras de noviembre, y [al final de la entrada](#el-backtest-con-los-datos-completos-23-dic), las nuevas. Los veredictos no cambian.

**Qué probé.** Contrastar con datos históricos cinco ideas sacadas de la literatura sobre compras de insiders, con las reglas de decisión escritas **antes** de ver ningún resultado: (H1) menos volatilidad previa rinde mejor; (H2) estar cerca de mínimos de 52 semanas, que es lo que premia el score, no rinde mejor que estar cerca de máximos; (H3) los compradores «oportunistas» rinden más que los rutinarios; (H4) la dilución reciente empeora el resultado; (H5) el exceso no sobrevive a costes razonables. Universo: 9.910 clusters de compras (3 o más insiders en 60 días, desde 2018) en 3.703 empresas; el análisis principal usa los 1.077 con capitalización de la época entre 50 y 2.000 M y precio disponible. Medida: exceso frente al IWM a 6, 12 y 24 meses, entrando 3 días hábiles después de la operación, con medianas, bootstrap agrupado por mes de entrada y un control con fechas al azar de las mismas acciones.

**Qué esperaba.** Algo de señal en volatilidad o en oportunistas, y que los mínimos de 52 semanas no ayudaran.

**Qué pasó.**
- **No hay ventaja del cluster.** Exceso mediano de **-11,2 %** a 12 meses y **-15,8 %** a 24, y solo el 38-40 % de los eventos bate al índice. Con fechas al azar de las mismas acciones sale -10,6 % y -19,0 % (p 0,61 y 0,24): lo mismo.
- **H1, sugerente, no significativa.** ρ de Spearman de -0,107 (p 0,009) y -0,099 (p 0,015); el tercil más volátil rinde entre 18 y 25 puntos menos en mediana. No llega al umbral que fijé (p < 0,005) al agrupar por mes.
- **H2, sin evidencia en ningún sentido.** Premiar mínimos no ayuda, pero premiar máximos tampoco (p = 0,41). Con score ≥ 25, la tesis V1 frente a la V2 da +9,4 puntos a 12 meses (p 0,41) y +22,3 a 24 (p 0,55), con 30 a 100 eventos por grupo.
- **H3, no se apoya.** Solo el 8,5 % de los insiders son «rutinarios» en small caps, y el efecto sale al revés (p 0,009 a 24 meses) y desaparece con un evento por empresa.
- **H4, no se apoya.** Las diluidas rinden más en mediana (+6,4 % frente a -12,4 % a 12 meses; p 0,11). El criterio de shelf o 8-K 3.02 no se pudo probar: la base solo lo guarda desde jul-2025.
- **H5.** El exceso mediano ya es negativo sin costes, así que con costes solo empeora. La media a 24 meses (+4,0 %) cae a +1,0 % con un 3 % de coste.
- **Secundaria.** La aceleración de ingresos es la única asociación positiva clara (ρ +0,108, p < 0,001 a 12 meses), pero puede ser solo «tener ingresos».

**Qué decidí.** No tocar el score de producción: son resultados exploratorios. Registrar volatilidad previa, aceleración de ingresos y dilución como campos de la V2, para evaluarlos hacia adelante sin cambiar nada.

**Virtud.** Las reglas estaban fijadas antes y se aplicaron tal cual: H1 se queda en «sugerente» aunque el p ingenuo lo pasaba. Revisé el código buscando datos del futuro y no encontré ninguno, y recalculé desde el CSV la mediana y la ρ de volatilidad: coinciden con el informe.

**Coste.** Es un techo, no un resultado. Al 33 % de los eventos le falta precio en Yahoo (en 2018-2021 solo se conserva entre el 33 y el 43 %), casi seguro por empresas deslistadas o quebradas, y eso sesga hacia arriba. La entrada cuenta desde la fecha de la operación y no de la presentación del Form 4, porque la base no guarda esa fecha. «Rutinario» sigue una versión cercana a la del artículo original, y la capitalización de la época solo se reconstruyó en el 26 % de los clusters. El análisis se corrió una vez sobre una caché parcial para probar el código y se vieron cifras provisionales antes de fijar el script final; no se cambiaron hipótesis ni umbrales después. Los scripts y los datos no están en este repositorio.

### El backtest con los datos completos (23 dic)

Al recuperar trimestres se puede calcular la capitalización de más casos, y la muestra principal pasa de 1.077 a 1.353.

| | Noviembre | Con los datos completos |
|---|---|---|
| Exceso mediano a 12 meses (con fechas al azar) | -11,2 % (-10,6 %) | -9,0 % (-10,6 %) |
| Exceso mediano a 24 meses (con fechas al azar) | -15,8 % (-19,0 %) | -17,1 % (-19,9 %) |
| H1, volatilidad: ρ a 12 y 24 meses | -0,107 y -0,099 | -0,105 y -0,125 |
| H2, tesis V1 menos V2 a 12 meses | +9,4 puntos (p 0,41) | +10,3 puntos (p 0,23) |
| H2, tesis V1 menos V2 a 24 meses | +22,3 puntos (p 0,55) | **-13,7 puntos** (p 0,54) |
| H4, diluidas frente a no diluidas a 12 meses | +6,4 % y -12,4 % | -2,1 % y -11,7 % (p 0,07) |
| Aceleración de ingresos: ρ a 12 meses | +0,108 (p < 0,001) | +0,107 (p 0,003) |

El cluster sigue sin ventaja frente a fechas al azar (p 0,27 y 0,18). Lo más útil es la fila de los 24 meses: la diferencia entre las dos tesis **cambió de signo** solo por completar los datos. Con 112 y 41 casos, esa comparación no sostiene ninguna conclusión, ni la de noviembre ni esta.

Queda un sesgo nuevo: solo recargué las empresas activas, así que las que dejaron de presentar cuentas siguen con huecos.

---

## Nemotron como tercer auditor: una prueba (16 nov)

> **Corrección (22 dic).** Los análisis de OI, OFLX y ASPS se auditaron con el 10-Q equivocado ([qué pasó](#el-10-q-nuevo-pisaba-al-anterior-22-dic)): afecta a 6 de los 50 y a una de las 15 «contradicciones reales». No conservo los datos de la prueba, así que las cifras de abajo no están recalculadas.

**Qué probé.** El proyecto ya usó Nemotron (vía OpenRouter) y lo retiró en septiembre por JSON roto y errores 429/503. Probé otra vez, ahora con la API de NVIDIA y el modelo Nemotron 3 Ultra (razonamiento apagado, temperatura 0), como **tercer auditor**: audita los 50 análisis que ya tienen sello, con el mismo prompt, el mismo verificador de citas y la misma regla del sello que producción. Como audita a los dos Detectives, es el control que faltaba para saber si Gemini es más estricto o si los análisis de Claude son peores. Después le pasé una a una mis 24 afirmaciones etiquetadas a mano ([13 nov](#etiquetar-a-mano-lo-que-marca-el-auditor-13-nov)).

**Qué esperaba.** Que fallara como la vez anterior.

**Qué pasó.**
- **Fiabilidad.** 50 de 50 respuestas con JSON válido, ningún error de la API, ninguna truncada, mediana de 9,6 s por auditoría. El 92,4 % de sus citas tiene soporte en el texto (390 de 422), como Claude de auditor (92,3 %) y mejor que Gemini (87,4 %).
- **Sobre los 23 análisis de Claude**, Gemini pone avisos en 18 (78 %) y Nemotron en 9 (39 %; p ≈ 0,02): Gemini es más estricto.
- **Pero con el mismo auditor**, Nemotron pone avisos en el 39 % de los análisis de Claude (9 de 23) y en el 11 % de los de Gemini (3 de 27; p ≈ 0,04). Hay un poco de las dos cosas: el sello de Gemini sobreestima, y los análisis de Claude parecen algo peores.
- **Contra mis 24 etiquetas** (cada afirmación pasada tal cual): Ultra marca `CONTRADICHA`, con cita verificada, 7 de mis 15 contradicciones reales y da por buenas 6 de mis 9 falsas alarmas. Sus avisos son reales 7 de 10 veces (70 %; los de Gemini, 15 de 24, 62 %). Otras 4 de las 15 las marca `SIN_RESPALDO`, un estado que el sello actual no cuenta. **Lightning**, el modelo pequeño, no detecta ninguna y 6 de sus 24 respuestas no sirvieron: descartado.
- Un cruce previo por parecido (dejando que Nemotron extrajera sus propias afirmaciones) solo coincidió en 7 de las 24, y por eso no concluye nada.

**Qué decidí.** No tocar el código por ahora. Es una prueba exploratoria que apunta a que Nemotron Ultra sirve de tercer auditor, y el siguiente paso es medirlo en un conjunto más grande, con errores plantados y con más empresas.

**Virtud.** La prueba se ejecutó sin escribir en la base ni en el repositorio, y la misma regla de sello se aplicó a los tres modelos. Una discrepancia que vi (el cruce por parecido) la descarté en vez de forzarla.

**Coste.** Con 10 avisos y 24 casos las cifras de precisión no son firmes. Mis 24 casos salieron de lo que Gemini ya había marcado, así que el recall de Nemotron frente a Gemini no se puede comparar. Las cifras marcadas por el código se calcularon con la versión actual del verificador (con sufijos K/M), no con la de cuando se pusieron los sellos. No he comprobado los límites del plan gratuito de NVIDIA, y los modelos de prueba pueden cambiar o desaparecer.

---

## Errores plantados: cuántos errores se le escapan al sello (17 nov)

> **Corrección (22 dic).** No guardé con qué texto se hizo cada caso, y en esas fechas parte de los 10-Q estaban [en el trimestre equivocado](#el-10-q-nuevo-pisaba-al-anterior-22-dic). No puedo saber a cuántos de estos casos afecta. Las 14 cifras cambiadas no dependen de ello (el código las busca en el texto que tenga delante); las frases invertidas, quizá sí.

**Qué probé.** Fabricar errores con la verdad conocida, para medir lo que el etiquetado manual no mide: cuántos errores deja pasar el sello. Primero, **cifras**: en 14 análisis sustituí una cifra de la tesis (que sí estaba en el texto) por otra que no. Después, **direcciones invertidas**: Claude Haiku reescribió 24 frases que el Auditor había dado por respaldadas para que afirmasen lo contrario, con el mínimo cambio y sin tocar cifras ni nombres (revisé a mano 20 de las 24). Tres auditores (Nemotron 3 Ultra, Claude Haiku y Gemini Flash) auditaron las mismas frases alteradas y las mismas originales, con el prompt, las citas y el sello de producción. Medí dos cosas por separado: la **cobertura** (¿el auditor extrae la frase alterada y la comprueba?) y el **recall** (¿la da por `CONTRADICHA`, con una cita que existe en el texto?).

**Qué esperaba.** Que el sello cazara casi todos los errores plantados.

**Qué pasó.**
- **Cifras: 14 de 14 detectadas.** Lo hace el código, no el modelo: cualquier cifra que no esté en el texto se marca, y las plantadas se eligieron para que no estuvieran. Prueba que el sello atrapa un número cambiado; no mide al modelo.
- **Direcciones invertidas: el sello deja pasar cerca de la mitad.**

| Auditor | Frases alteradas válidas | Extrae y comprueba la frase | Recall (`CONTRADICHA` con cita verificada) | Originales con avisos |
|---|---|---|---|---|
| Nemotron 3 Ultra | 24 | 19 | **14 de 24 (58 %)** | 5 de 24 |
| Claude Haiku | 24 | 17 | 11 de 24 (46 %) | 6 de 24 |
| Gemini Flash | 20 | 16 | 9 de 20 (45 %) | 12 de 21 |

- **Hay un hueco de cobertura.** El Auditor solo comprueba las 3 a 6 afirmaciones que él mismo elige. Entre un 20 y un 29 % de las frases alteradas ni siquiera llegaron a comprobarse (5 de 24 con Nemotron, 7 de 24 con Claude, 4 de 20 con Gemini). Entre las que sí se comprobaron, el recall sube a 14 de 19 (Nemotron), 11 de 17 (Claude) y 9 de 16 (Gemini).
- **Hechos frente a valoraciones.** Separé a mano las plantas que son un hecho comprobable («están vendiendo» en vez de «comprando», «deja el cargo de CEO») de las valoraciones («capital impaciente», «barreras de entrada reducidas»). En los hechos, Nemotron detecta 7 de 10, Claude 6 de 10 y Gemini 3 de 9. En las valoraciones, 7 de 14, 5 de 14 y 6 de 11.
- **Ninguna frase original se dio por contradicha** (0 de 69 entre los tres auditores): sobre estas frases no hay falsas alarmas.
- **Gemini sigue siendo el más estricto** con los textos sin tocar (12 de 21 originales con avisos, frente a 5 de 24 y 6 de 24), como ya vi en [la prueba de Nemotron](#nemotron-como-tercer-auditor-una-prueba-16-nov).

**La primera versión salió mal, y lo cuento.** Mi primer intento de invertir direcciones cambiaba palabras sueltas por un diccionario y daba frases rotas («La empeora combinada…»). Salió un 1 de 10, y eso medía mi error y no al Auditor. Lo descarté: no guardaba además qué afirmaciones extraía el auditor, así que no distinguía «no lo vio» de «lo vio y lo dio por bueno».

**Corrección (18 nov).** Medí «frase comprobada» con un parecido de palabras que penaliza las afirmaciones cortas. Con una medida más justa (cuántas palabras de la afirmación extraída están en la frase alterada), la cobertura del prompt actual es de 21 de 24 con Nemotron, 19 de 24 con Claude y 18 de 20 con Gemini. El hueco existe, pero es del 10 al 21 %, no del 20 al 29 %. El recall estricto de la tabla se calculó con la medida antigua, y no he podido recalcularlo con la nueva.

**Qué decidí.** No cambiar todavía el código. Las dos mejoras que se desprenden son: que el Auditor compruebe **todas** las frases factuales de la tesis y no solo las que él elige, y que el sello cuente también `SIN_RESPALDO` (hoy no cuenta).

**Virtud.** Por primera vez hay una cifra de lo que el sello deja pasar y una causa concreta (la cobertura), medida con tres modelos sobre las mismas frases.

**Coste.** Las plantas las escribió Claude, y se eligieron entre frases que Nemotron ya había dado por respaldadas, así que Nemotron tiene ventaja en cobertura. Los errores son de una sola frase y de un tipo (dirección), más fáciles que los reales. La separación entre hecho y valoración es mía y subjetiva. Son 20 a 24 casos por auditor: las diferencias entre modelos no son demostrables. A Gemini le fallaron 4 plantas por errores 503 del servidor. Y a mitad de la prueba se agotó el saldo de la API de Anthropic y hubo que recargarlo.

---

## Cobertura: pedirle al Auditor todas las frases (17 nov)

**Qué probé.** La prueba de [errores plantados](#errores-plantados-cuántos-errores-se-le-escapan-al-sello-17-nov) señaló como hueco principal que el Auditor solo comprueba las 3 a 6 afirmaciones que él elige. Repetí la prueba de las 24 frases alteradas con Nemotron 3 Ultra cambiando una sola cosa del prompt: en vez de «las 3 a 6 afirmaciones más importantes», «todas las afirmaciones factuales comprobables, una por cada frase que afirme un hecho (hasta 15)». Mismo verificador de citas, mismas reglas de sello, mismas frases.

**Qué esperaba.** Que la cobertura subiera mucho y el recall bastante menos, porque comprobar una frase no es lo mismo que acertar.

**Qué pasó.**

| Prompt | Frases alteradas comprobadas | Recall (`CONTRADICHA` con cita verificada) | Recall contando también `SIN_RESPALDO` | Originales con avisos |
|---|---|---|---|---|
| Actual (3-6 afirmaciones) | 19 de 24 | 14 de 24 (58 %) | 14 de 24 | 5 de 24 |
| Todas las frases (hasta 15) | **23 de 23** | 15 de 23 (65 %) | 17 de 23 (74 %) | 6 de 23 |

- La cobertura pasa del 79 % al 100 % y el número de afirmaciones extraídas de 6 a 15 de mediana.
- El recall sube poco (+1 con la regla estricta, +3 con la amplia): con 23-24 casos no es una mejora demostrable. Comprobar una frase no basta; el modelo sigue dando por buenas algunas frases invertidas.
- Ninguna frase original se dio por contradicha en ninguna de las dos configuraciones.
- El coste de salida casi no cambia (en torno a 1.100-1.600 tokens por auditoría). A cambio, **2 de 48 respuestas no fueron JSON válido** (con el prompt actual, ninguna de 48).
- **`SIN_RESPALDO` en el sello:** con el prompt actual, contarlo añade 0 detecciones con Nemotron, 1 con Claude y 2 con Gemini sobre 24 casos, y volvería `CON_AVISOS` a la mayoría de los análisis (20 de 29 `VERIFICADO` tienen alguna afirmación sin respaldo). No lo cuento.

**Qué decidí (primera lectura, con solo Nemotron).** No cambiar todavía el prompt de producción. El dashboard, la API y el orquestador filtran por la versión del Auditor: subir a la versión 3 ocultaría los 50 sellos actuales hasta volver a auditarlos. Es una decisión que quiero tomar a propósito y no como efecto lateral. Mientras tanto, queda añadido **Nemotron como proveedor opcional** (apagado por defecto, con 11 tests): ni el Detective ni el Auditor lo usan salvo que se pida a mano.

**Qué pasó con Claude y con Gemini (18 nov).** Repetí la prueba con los otros dos modelos. Antes de leer nada hubo que limpiar los datos: un lanzamiento duplicado mío dejó registros repetidos (95 filas para 48 pruebas en Claude), y había un proceso de Gemini golpeando una cuota agotada, que paré. Después de deduplicar:

| Auditor | Prompt | Frases alteradas comprobadas | Recall contando `SIN_RESPALDO` | Originales con avisos |
|---|---|---|---|---|
| Nemotron | actual | 21 de 24 | 15 | 5 de 24 |
| Nemotron | todas las frases | 23 de 23 | 18 | 6 de 23 |
| Claude | actual | 19 de 24 | 16 | 6 de 24 |
| Claude | todas las frases | **19 de 24** | **12** | 5 de 24 |
| Gemini | actual | 18 de 20 | 14 | 12 de 21 |
| Gemini | todas las frases | 6 de 6 | 5 | 4 de 6 |

(La cobertura de esta tabla usa la medida más justa explicada en la corrección de [errores plantados](#errores-plantados-cuántos-errores-se-le-escapan-al-sello-17-nov), y por eso difiere de las cifras de arriba, que usaban la antigua.)

- **No generaliza.** Con Nemotron, «todas las frases» mejora la cobertura. Con Claude no la mejora y el recall baja de 16 a 12. Con Gemini no hay datos: su plan gratuito se agotó y solo se completaron 6 de 24 pruebas.
- Una medida mía resultó engañosa y la he corregido: con 15 afirmaciones más pequeñas, el parecido por palabras bajaba aunque la frase sí se hubiera comprobado, y Claude parecía empeorar la cobertura (13 de 24) cuando en realidad no cambia.

**Qué decidí (revisado).** No cambiar el prompt del Auditor ni subir la versión. La mejora no es general y con dos de tres modelos no medidos o en contra no hay base. La cobertura sigue siendo un hueco menor; el cuello de botella es que el modelo, aun comprobando la frase, la da por buena. Rectifico lo que dije al terminar el experimento con Nemotron: entonces recomendaba subir a la versión 3, y con estos datos ya no.

**Virtud.** Se separó con una sola variable lo que mide cada cambio: la cobertura se arregla con el prompt, pero el recall depende de que el modelo razone bien, y ahí sigue en torno al 60-70 %.

**Coste.** Una sola configuración, un solo modelo y 23-24 frases: el recall casi no se mueve. Dos respuestas con JSON inválido son pocas para hablar de tasa. Con el prompt nuevo habría que repetir la medición en Claude y Gemini antes de tocar producción.

---

## Otros lectores para las mismas etiquetas, y qué dice la literatura (27 nov)

> **Corrección (22 dic).** «El margen bruto del 55,8 % que no existe» **sí existe**: está en el 10-Q de junio de OFLX, y Opus leyó el de septiembre ([qué pasó](#el-10-q-nuevo-pisaba-al-anterior-22-dic)). Los avisos reales de Nemotron son 4 de 10 como mucho (17–69 %), no 5. Y el acuerdo «estable» en las cifras engañaba: en tres de ellas todos los lectores coincidíamos porque todos teníamos delante el mismo documento equivocado.

**Qué probé.** Tres cosas con los casos ya [etiquetados a mano](#etiquetar-a-mano-lo-que-marca-el-auditor-13-nov) y los avisos de la [prueba de Nemotron](#nemotron-como-tercer-auditor-una-prueba-16-nov).
1. Una segunda lectura ciega de 26 de mis 50 casos (12 cifras y 14 afirmaciones, elegidos por categoría de mi primera etiqueta, no al azar, mezclados y renumerados). La hizo otro LLM. Además, un etiquetador distinto (Opus, sin acceso a ninguna etiqueta previa) leyó los mismos 26.
2. Un etiquetador Opus, con el texto fuente completo para buscar, para los 10 avisos «contradicha» que solo da Nemotron y 14 de sus 32 afirmaciones «sin respaldo» (elegidas al azar).
3. Una ronda de literatura sobre verificación de afirmaciones, LLM como juez, LLM con filings de la SEC y evaluación con pocos datos. Cada informe se leyó solo con fuentes primarias, pero algunos tienen secciones y tablas anotadas de forma aproximada y dos preprints de 2026 se leyeron solo en el resumen.

**Qué esperaba.** Que mis etiquetas fueran bastante estables y que las de otros lectores solo difirieran en casos dudosos.

**Qué pasó.**
- **Acuerdo en los 26 casos:** yo frente al otro LLM, 21 de 26 (kappa 0,76; IC 95 % por bootstrap 0,55–0,94). Yo frente a Opus, 15 de 26 (kappa 0,48; 0,24–0,70). Los tres solo coinciden en 15.
- **Cifras:** estables (10 o 11 de 12 en todas las parejas). **Afirmaciones:** no hay acuerdo fiable (yo frente a Opus, 5 de 14, kappa 0,14; yo frente al otro LLM, 10 de 14).
- De las 14 afirmaciones, 8 eran «reales» para mí, 8 para el otro LLM y 4 para Opus. Opus marca además 4 como indecidibles. La muestra no es aleatoria y Opus ve lo mismo que yo vi (la cita y su entorno), pero el 62 % de [mis etiquetas](#etiquetar-a-mano-lo-que-marca-el-auditor-13-nov) depende del lector y no debo darlo como valor único.
- **Avisos nuevos de Nemotron (10):** según Opus, 5 eran errores reales que el Auditor original no marcó (4 de cifra o de contexto: el margen bruto del 55,8 % que no existe, los $120 M de crédito que son el tamaño y no lo disponible, una compra del CEO 7 meses antes del ATM y no 10–15 días, y -$1,1 M de ajustes netos frente a -$17,2 M, que es la cifra bruta). 3 eran fallos del Auditor, 1 pedantería y 1 indecidible. Con 10 casos el intervalo del 50 % es 24–76 %.
- **«Sin respaldo» de Nemotron (14):** 9 estaban en el documento, sobre todo en el bloque de datos estructurados (aceleración, short interest, shelf registration); 3 eran interpretaciones del Detective y solo 2 eran faltas reales (intervalo de las 2: 4–40 %). No sé por qué las marcó.
- **Literatura (lo que apoya o matiza):** la precisión de los avisos no mide la cobertura, que hay que reportar aparte; el recall del 40–60 % de verificadores con LLM es habitual; el error más frecuente en cifras de filings es el desajuste de contexto, que un chequeo de «la cifra aparece» no detecta; los jueces de familias distintas no tienen errores independientes (la independencia real la da el código); los errores plantados miden «este tipo de alteración» y no el recall real; y con n≈24 no se puede declarar mejor a un auditor. Kim, Muhn y Nikolaev (2024) está retirado en arXiv y no lo cito.

**Qué decidí.** No contar «sin respaldo» en el sello: con esta muestra añadiría sobre todo falsas alarmas. Reportar siempre con intervalo de Wilson y tratar los errores plantados como cota, no como recall. Declarar la fecha de corte de los modelos en cualquier evaluación con LLM sobre datos históricos. Las etiquetas de un LLM se declaran como lectores adicionales y nunca como verdad de referencia.

**Virtud.** Ahora sé que las cifras decididas son estables entre lectores, y que el límite de la fiabilidad está en las afirmaciones, donde el aviso es ambiguo con solo la cita y su entorno.

**Coste.** Sigo sin un segundo etiquetador humano. 26 y 24 casos son pocos, no aleatorios, y un solo modelo (Opus) hizo de tercer lector. Un LLM que etiqueta avisos de LLM no cierra la pregunta de cuántos errores reales deja pasar el sello.

---

## El 10-Q nuevo pisaba al anterior (22 dic)

**Qué probé.** Volver a comprobar, contra el informe original de la SEC, tres cifras de OFLX y OI que el Auditor había marcado y que yo mismo había etiquetado como error el 13 de noviembre.

**Qué esperaba.** Confirmar las etiquetas.

**Qué pasó.** Las tres cifras existían. El Detective había leído el 10-Q de junio y las sacó de ahí; el Auditor, semanas después, las buscó en el de septiembre. El programa guardaba cada 10-Q en «el último trimestre anterior a la fecha de presentación». Si los datos numéricos del trimestre nuevo aún no estaban en la base, ese trimestre era el anterior, y el informe de septiembre se guardaba encima del de junio.

Descargué de la SEC el informe que correspondía a cada uno de los 328 textos guardados:

| Resultado | Textos |
|---|---|
| Son del trimestre en el que estaban guardados | 180 |
| Son de otro trimestre, identificado contra el original | 121 |
| Son de otro trimestre, según la fecha que da el propio texto | 27 |

Es decir, **148 de 328 (45 %) estaban mal**. El fallo estaba en el proyecto desde la primera versión que hay en git (29 de julio).

**Qué decidí.** Emparejar cada informe por la fecha de cierre que declara la SEC (`reportDate`) y, si ese trimestre no está en la base, cargarlo o no guardar nada. Cada texto lleva ahora el número del informe del que sale. Si el informe cambia, el análisis se repite, y el Auditor no sella uno escrito con otro documento. Reparé los textos de la base y añadí una comprobación en cada pasada que lee la fecha en el propio texto y avisa por Telegram: pasó de 143 avisos a 0. En los 322 informes correctos de la SEC, esa comprobación acierta en 316 y en los otros 6 no encuentra fecha; la regla la elegí mirando esos mismos informes, así que en otros puede acertar algo menos.

**Qué cambia en lo publicado.** De las cifras marcadas, las que eran errores de verdad pasan del 73 % al 53 % (8 de 15), y de las afirmaciones, del 62 % al 58 % (14 de 24). Las entradas afectadas llevan su nota de corrección.

**Virtud.** Los avisos falsos del Auditor eran la pista, y estaban ahí desde el primer día. Ahora la comprobación no usa el mismo dato con el que se guarda, que era la razón de que nada saltara.

**Coste.** Yo etiqueté a mano con el mismo documento equivocado delante y le di la razón al Auditor; otros dos lectores, también. Que varios lectores coincidan no sirve si todos leen lo mismo mal. Los análisis anteriores a la reparación pueden llevar citas de otro trimestre, y no los he revisado uno a uno.

## Trimestres que se borraban entre sí (23 dic)

**Qué probé.** Al reparar los 10-Q, comparé la base con su copia. Los datos de 97 empresas habían cambiado, y entre ellas faltaban 79 trimestres que antes estaban, casi todos de septiembre de 2025. Busqué por qué.

**Qué esperaba.** Un fallo en la recarga que acababa de añadir.

**Qué pasó.** La recarga lo hizo visible, pero la causa era más vieja. La base identificaba cada trimestre por su año y trimestre fiscal, y esos dos datos, en la SEC, describen el informe que publica la cifra, no la cifra. El informe de septiembre de 2026 trae también, para comparar, los datos de septiembre de 2025, y los dos llegan con la etiqueta de 2026. Para la base eran el mismo trimestre y solo quedaba uno.

El 7 de noviembre ya había visto esas etiquetas. Entonces corregí cómo las leía el score y escribí que no tocaba los datos.

**Qué decidí.** Identificar cada trimestre por su fecha de cierre. El año y el trimestre fiscal se quedan solo como nombre para leer. Hice una copia de la base, cambié la clave y volví a cargar las 3.342 empresas activas con datos trimestrales.

| | Antes | Después |
|---|---|---|
| Trimestres guardados (3.338 empresas que siguen activas) | 34.388 | 63.020 |
| Empresas sin ningún cierre del otoño de 2025 | 430 | 200 |

De los trimestres nuevos, **9.679 eran huecos en medio de la serie, en 3.131 empresas (el 94 %)**. El resto es historia más antigua o más reciente que lo guardado. No se perdió ningún cierre ni ningún texto. De las 200 que siguen sin otoño, miré 15: en 10 es su cuarto trimestre fiscal, que solo se publica dentro del informe anual y este proyecto no carga; las otras 5 apenas tienen datos trimestrales de ingresos.

**Resultado.** El score cambia en 62 de 89 empresas. De las 16 candidatas salen 9 y entran 10. Con IBIO, que seguía de baja desde octubre por falta de datos recientes y ya tiene los de septiembre, son **18**.

**Otro fallo que salió al relanzar los análisis.** El programa buscaba cada empresa por su ticker, y los tickers se reutilizan: SMRT fue Stein Mart y hoy es SmartRent. El Detective cogía la antigua, no encontraba su informe y SmartRent se quedaba sin análisis. Ahora se elige la empresa activa y, si hay dos, la que tiene operaciones de insiders más recientes. Entre las puntuadas había 5 tickers repetidos, y ningún análisis guardado se hizo con la empresa equivocada.

**Virtud.** La comparación con la copia anterior, trimestre a trimestre, es lo que permite afirmar que no se perdió nada.

**Coste.** Más de la mitad de la lista de candidatas era consecuencia de datos que faltaban. Las listas anteriores salieron de esas series. El [backtest del 16 de noviembre](#backtest-de-las-ideas-de-la-literatura-16-nov) también: leyó de esta base los ingresos y las acciones con las que estimé la capitalización. Lo he [repetido con los datos completos](#el-backtest-con-los-datos-completos-23-dic): los veredictos no cambian, pero una de las comparaciones cambia de signo. Y 623 empresas tienen todavía algún trimestre con el nombre repetido, porque la propia SEC da mal el año o porque el dato sale de un informe anual. El score no usa ese nombre, y las gráficas del dashboard colocan ahora cada trimestre por su fecha de cierre, porque con el nombre dos trimestres se sumaban en una barra.

---

## Empresas que el sistema había dejado de mirar (24 dic)

**Qué probé.** Al recuperar los trimestres vi 54 empresas dadas de baja que tenían datos de 2026. Contrasté toda la tabla con la lista de la SEC de quién cotiza hoy.

**Qué esperaba.** Unos pocos casos sueltos.

**Qué pasó.** Había dos fallos, y los dos dejaban empresas fuera sin avisar:

- **Bajas por error.** En julio, el sistema archivó empresas porque creía que su último trimestre era de hace años, y ninguna pasada volvía a mirar una empresa archivada. **470 cotizaban en bolsa y tenían cuentas recientes.**
- **Tickers antiguos.** El cargador guarda el ticker la primera vez que ve la empresa y no lo actualiza. Cuando la empresa cambia de nombre, Yahoo no da precio, y sin precio el filtro no la evalúa. Les pasaba a **262 empresas activas** y a 69 de las recuperadas. aTyr, por ejemplo, seguía como `LIFE`, que hoy es el ticker de otra empresa.

**Qué decidí.** Reactivarlas, poner al día los tickers y añadir `revisar_empresas.py` a la pasada completa, para que las dos cosas se comprueben siempre. El mismo script pone al día el nombre, que los modelos leen al analizar: 365 empresas tenían otro. Los primeros análisis de TLSI y NXH, de esa misma mañana, se hicieron todavía con el nombre antiguo.

**Resultado.** Las candidatas pasan de 18 a **24**. Entran NRGV y PAL, que estaban de baja, y TLSI, NXH, KWY y SVC, que tenían el ticker antiguo. Casi todas las demás son demasiado grandes, demasiado pequeñas o no tienen bastantes compras de directivos.

**Virtud.** El contraste es con una fuente externa, no con mi propia base, que era justo lo que estaba mal.

**Coste.** Durante meses, las listas de candidatas salieron de un universo incompleto. La revisión tarda unos 20 minutos, y por eso va en la pasada completa y no en la normal: entre dos pasadas completas, un ticker que cambie seguirá sin precio.

---

## Un informe presentado que la SEC tarda en resumir (30 dic)

**Qué probé.** Saco las cifras de cada trimestre de `companyfacts`, el fichero de la SEC que junta los informes de una empresa. VIRC presentó su 10-Q de octubre el 7 de diciembre y el 30 seguía sin aparecer ahí. Sin trimestre no hay dónde guardar el texto, y sin texto no hay análisis. Probé a leer las cifras del XML del propio informe.

**Qué esperaba.** Que las cifras coincidieran con las del fichero, con alguna diferencia por etiquetas o por periodos acumulados.

**Qué pasó.** En 30 empresas puntuadas, elegidas al azar, quité de `companyfacts` el último 10-Q y lo reconstruí desde el informe. **Los trimestres salieron idénticos en las 30.**

**Qué decidí.** En las candidatas, si falta el último 10-Q, el cargador lo completa con el propio informe. Cuando la SEC lo añade, sus datos sustituyen a los míos en la misma fila. Si el informe no se puede leer, avisa y sigue con lo que había.

**Resultado.** VIRC ya tiene su trimestre y su texto, pero su score baja de 28 a 22 y deja de ser candidata: con octubre dentro, las ventas ya no aceleran. A GSHD le pasa lo mismo con el informe de septiembre (de 25 a 21), que sí estaba en `companyfacts` y solo faltaba cargar. Las candidatas pasan de 24 a **22**.

**Coste.** Una o dos peticiones más a la SEC por candidata atrasada. En la pasada completa no lo hago con las demás activas. Y queda una duda: el score compara cada trimestre con el anterior, así que en un negocio estacional como el de VIRC (muebles escolares, que se venden en verano) puede confundir la temporada con un cambio de ritmo.

---

## El cuarto trimestre y la caja que faltaban (31 dic)

**Qué probé.** La SEC casi nunca tiene el cuarto trimestre suelto: el 10-K da el año entero. Con la caja es peor, porque los 10-Q solo publican lo que va de año. Como solo guardo periodos de unos 90 días, perdía las dos cosas. Probé a calcularlos restando acumulados (el año menos nueve meses, los nueve menos los seis...).

**Qué esperaba.** Perder algún salto entre trimestres en la aceleración de ventas, y poco más.

**Qué pasó.** El hueco era mayor. En las 115 empresas puntuadas, **600 de los 623 datos de caja eran de primeros trimestres**. El punto que dice premiar la mejora de los últimos cuatro trimestres comparaba, casi siempre, un primer trimestre con el de tres años antes.

La resta directa fallaba en el 15 % de los cuartos trimestres que sí están publicados, casi siempre en empresas que habían rehecho sus cuentas: el año va ya con el criterio nuevo y los nueve meses con el antiguo. Al descartar esos casos **acierta en 1.634 de 1.646 (99,3 %)** y deja 247 sin calcular.

Después lo pasé por el histórico (compras de tres o más directivos desde 2018, empresas de 50 a 2.000 M$), usando en cada fecha solo las restas que ya se podían hacer. Exceso mediano frente al IWM de las que llegan a 25 puntos:

| | Score actual | Con el cuarto trimestre | Con eso y la caja |
|---|---|---|---|
| 12 meses | -10 % (162 casos) | -9 % (174) | -5 % (256) |
| 24 meses | -21 % (118) | -20 % (129) | -14 % (208) |

Parece una mejora, pero no se distingue del azar: las empresas que entran rinden igual que las que salen (p = 0,94 y 0,91). Ninguna de las tres versiones bate al índice.

**Qué decidí.** Corregirlo porque el score no medía lo que dice, no porque elija mejor. `enriquecedor_xbrl.py` calcula los trimestres que faltan y, si la resta es dudosa, deja el hueco. La fórmula del score no cambia.

**Resultado.** Todavía no está aplicado a la base. Con los datos del 31 de diciembre, las candidatas pasarían de 22 a 29: siguen 11, salen 11 y entran 18.

**Coste.** Que la mitad de la lista cambie al completar los datos dice que el score es frágil. Hay que recargar los trimestres de todas las empresas, volver a analizar las candidatas nuevas y empezar otra vez la comparación entre la V1 y la V2. Y las empresas que rehacen sus cuentas siguen con huecos.

---

## Lo que todavía no sé

Cada pregunta tiene una forma de medirla.

1. **¿Cuántos errores se le escapan al sello?** [Las etiquetas a mano](#etiquetar-a-mano-lo-que-marca-el-auditor-13-nov) midieron cuántas de sus alarmas son reales (58 % de las afirmaciones, 53 % de las cifras decididas, ya corregidas), pero no lo que deja pasar. Habría que etiquetar a mano análisis completos, `VERIFICADO` incluidos, y contar los errores que no avisó.
2. **¿Reduce errores el Auditor v2 en la práctica?** La prueba de [errores plantados](#errores-plantados-cuántos-errores-se-le-escapan-al-sello-17-nov) midió que deja pasar cerca de la mitad de los errores de dirección plantados y que la cobertura es el principal hueco. Falta medirlo con errores naturales y con plantas elegidas sin depender de ningún auditor.
3. **¿Qué parte de la inestabilidad del veredicto es ruido del modelo?** Re-analizar la misma empresa N veces con los mismos datos y el mismo protocolo, y contar cuánto cambia. Hoy tengo 8 pares del mismo protocolo, con datos posiblemente distintos.
4. **¿Debe el sello avisar por afirmaciones sin respaldo?** Con una muestra de 14 avisos de Nemotron, Opus decidió que 9 sí estaban en el documento y solo 2 eran faltas reales ([27 nov](#otros-lectores-para-las-mismas-etiquetas-y-qué-dice-la-literatura-27-nov)); por eso sigo sin contarlas. Falta repetirlo sobre los análisis ya verificados y con más de un lector humano.
5. **¿Aporta algo un modelo mayor como Detective?** Sonnet en unas decenas de empresas, contra Haiku, con la misma vara de citas con soporte y desacuerdo.
6. **¿Bate la señal al mercado cuando se resuelve el sesgo de supervivencia?** Con datos que conserven las empresas deslistadas, un grupo de control (empresas parecidas sin cluster) y el análisis guardado en el repo con su script.
7. **¿Hay diferencia entre la tesis V1 y la V2?** Hay que esperar: medianas de exceso a 12 y 24 meses frente al IWM, con intervalo por bootstrap. Con unas decenas de candidatas por brazo, solo se verían diferencias enormes.
8. **¿Discrimina el veredicto de los agentes?** Hoy el único contraste (57 casos ciegos, `INTERESANTE` igual que `NADA_INTERESANTE`) es del Detective antiguo. Habría que repetirlo con el protocolo 2 y con muestra más grande.
9. **¿Sirve el contexto RAG?** Tienen embedding 351 trimestres y 494 eventos 8-K. Habría que comparar análisis con y sin él.
10. **¿Anclan el score los veredictos?** En los 62 análisis del protocolo 2 no hay ningún `NADA_INTERESANTE`, con distribución idéntica en los dos modelos (42 / 20). Habría que ocultar el score en el prompt de una muestra y ver si el veredicto cambia.
11. **¿Importa que el Detective solo vea 12.000 caracteres del MD&A?** El texto medio tiene unos 50.000 y el verificador comprueba contra el texto completo. Habría que contar cuántas citas aceptadas caen fuera de la parte que el modelo vio, y probar con más contexto.
12. **¿Es buen diseño el propio score?** Los pesos (cuatro sub-scores de 0 a 10), qué señales cuentan y cómo se mide la aceleración no están contrastados con la literatura. Habría que revisar qué dice sobre compras de insiders, aceleración de ingresos y posición en el rango de 52 semanas, y comparar variantes sobre los mismos datos.
