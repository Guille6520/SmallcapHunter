# SmallCap Hunter

[![tests](https://github.com/Guille6520/SmallcapHunter/actions/workflows/tests.yml/badge.svg)](https://github.com/Guille6520/SmallcapHunter/actions/workflows/tests.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**Un sistema de LLM que lee los informes de la SEC de small caps de EE. UU. y comprueba con código cada cita.** Dos modelos analizan cada empresa a ciegas, un programa comprueba que cada cita existe en el documento original y un Auditor cruzado sella cada análisis.

[Lo que aprendí, en una página](docs/hallazgos.md) · [Límites](docs/limitaciones.md) · [Cómo arrancarlo](docs/arranque.md)

![Demostración del dashboard: candidatas con el voto de cada modelo, ficha con citas verificadas y sellos del Auditor](docs/demo.gif)

Lo construí como inversor, después de más de diez años en los mercados: quería una herramienta que leyera por mí los informes que no tengo tiempo de leer, y que me dijera cuánto fiarme de lo que cuenta.

## Qué hace

1. **Datos públicos de la SEC**: compras de insiders (Form 4), métricas trimestrales (XBRL), 10-Q, 8-K y 13D/G.
2. **Filtros y un score de 0 a 40**, sin modelos: de 11.251 empresas quedan 18 candidatas.
3. **Dos «Detectives» a ciegas** (Claude Haiku 4.5 y Gemini 2.5 Flash, orquestados con LangGraph) escriben una tesis con citas literales. Ninguno ve lo que dice el otro.
4. **Un verificador que es código, no un modelo**, comprueba que cada cita está en el documento.
5. **Un Auditor cruzado** (cada modelo revisa al otro) contrasta cifras y afirmaciones y pone un sello: `VERIFICADO` o `CON_AVISOS`.

Hasta hoy: 187 análisis en 64 empresas, 348 llamadas a modelos y unos 3,7 $ de gasto total. Python, PostgreSQL con pgvector, LangGraph, FastAPI, Streamlit, Docker Compose y 394 tests que corren sin red ni claves.

## Arquitectura

![Arquitectura: de los datos de la SEC a la candidata con sus votos y sellos](docs/architecture.svg)

Alrededor del pipeline hay un orquestador que hace una pasada a mano o cada 48 horas (`--daemon`) y solo analiza empresas con datos nuevos, control de la cuota gratuita de Gemini, registro de coste y latencia de cada llamada, alertas por Telegram cuando algo se degrada y copias de seguridad que se verifican leyéndolas de vuelta. Detalle en [operacion.md](docs/operacion.md).

## Lo que está medido, y lo que no

| Pregunta | Lo que sé hoy | Dónde |
|---|---|---|
| ¿Se inventan las citas los modelos? | Con el primer prompt, el verificador marcaba como alucinación 10 de 21 análisis de Claude y 20 de 51 de Gemini. Con el actual, 0 de 81, y el 95 % de las citas tiene soporte en el texto. Parte de la mejora es medir mejor, no mejores modelos. | [evaluacion-citas.md](docs/evaluacion-citas.md) |
| ¿Sirve un auditor que da su propio veredicto? | No. Mi primer Auditor declaró que el análisis empeoraba en 96 de 130 auditorías, y en 24 de 24 cuando revisaba los suyos. Era ruido. Lo rehíce para que verifique en vez de opinar. | [Auditor v1](docs/registro-experimentos.md#el-auditor-v1-daba-un-veredicto-y-era-ruido-oct) y [v2](docs/registro-experimentos.md#el-auditor-v2-en-producción-7-nov) |
| ¿Coinciden los dos modelos? | En 18 de 36 empresas: lo mismo que el azar. Por eso enseño los dos votos y no una media. | [limitaciones.md](docs/limitaciones.md) |
| ¿Es fiable el sello del Auditor? | En parte. Etiqueté a mano 24 afirmaciones que el Auditor dio por contradichas: 14 eran errores reales (58 %; intervalo 39–76 %). De 26 cifras marcadas por el código pude decidir 15, y 8 eran errores reales (53 %; 30–75 %). Antes publiqué 62 % y 73 %: [cuatro casos se habían comprobado contra el informe equivocado](docs/hallazgos.md#1-comprobar-cada-cita-no-sirve-de-nada-si-el-documento-no-es-el-correcto). Muestra pequeña, y en las afirmaciones el resultado depende de quién las lea. Lo que no he medido es cuántos errores se le escapan a un `VERIFICADO`, y el resultado depende demasiado de qué modelo audita. | [limitaciones.md](docs/limitaciones.md) |
| ¿La selección bate al mercado? | **No hay evidencia de que lo haga.** En 1.077 clusters de compras desde 2018, el exceso mediano frente al IWM fue de -11 % a 12 meses, igual que con fechas al azar, y es un techo por sesgo de supervivencia. Es una herramienta de investigación, no un consejo de inversión. | [backtest](docs/registro-experimentos.md#backtest-de-las-ideas-de-la-literatura-16-nov) |

Es una herramienta de investigación, no un selector de acciones.

## Cómo arrancarlo

```bash
git clone https://github.com/Guille6520/SmallcapHunter.git
cd SmallcapHunter
cp .env.example .env        # rellena al menos DB_PASSWORD
docker compose up -d --build
```

Levanta Postgres con pgvector, la API (<http://localhost:8000/docs>) y el dashboard (<http://localhost:8501>). La base arranca **vacía**: para ver datos hay que ejecutar la ingesta y el orquestador, que se explican paso a paso en [arranque.md](docs/arranque.md). Las claves de Anthropic y Gemini solo hacen falta para analizar.

## Documentación

| Documento | Qué cuenta |
|---|---|
| [hallazgos.md](docs/hallazgos.md) | Lo que aprendí: cinco hallazgos en una página |
| [registro-experimentos.md](docs/registro-experimentos.md) | El detalle de cada prueba: qué esperaba, qué pasó y qué decidí |
| [limitaciones.md](docs/limitaciones.md) | Todo lo que no sé o no funciona, con sus cifras |
| [evaluacion-citas.md](docs/evaluacion-citas.md) | Cómo se midió si los modelos se inventan las citas |
| [arranque.md](docs/arranque.md) | Instalación, ingesta, pipeline, orquestador, dashboard y estructura del código |
| [operacion.md](docs/operacion.md) | Observabilidad, alertas, tests y CI |

## Lo siguiente

1. **Medir lo que el sello deja pasar**: etiquetar a mano 30 análisis completos, incluidos los `VERIFICADO`, para saber cuántos errores no avisa. Ya medí cuántos de sus avisos son reales.
2. **Experimentos de evaluación**: repetir análisis con los mismos datos, quitar el score del prompt, dar más texto a los modelos y plantar errores para medir al Auditor.
3. **Evaluar hacia adelante** lo que el backtest dejó como sugerente (volatilidad previa, aceleración de ingresos) como campos registrados en la V2, sin tocar el score.
4. **Dar forma de paquete al código** y validar las respuestas de los modelos con esquemas.
5. **Una demo con datos de ejemplo** y versión en inglés.

## Licencia

MIT, ver [LICENSE](LICENSE).

> Proyecto de investigación sobre datos públicos de la SEC. No es un producto financiero ni un consejo de inversión.
