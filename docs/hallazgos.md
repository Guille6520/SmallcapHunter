# Lo que aprendí

Cinco cosas que no sabía al empezar, con el número que me convenció de cada una. El detalle de cada prueba, con lo que salió mal, está en el [registro de experimentos](registro-experimentos.md).

## 1. Comprobar cada cita no sirve de nada si el documento no es el correcto

Un programa comprueba que cada cita existe en el informe de la SEC. Durante semanas lo hizo bien, pero a veces contra el informe equivocado: cuando llegaba uno nuevo, se guardaba encima del anterior. El Auditor marcó como falsas cifras que eran correctas, y yo, etiquetando a mano con el mismo documento delante, le di la razón. Al corregirlo, los avisos de cifras que eran errores de verdad bajaron **del 73 % al 53 %**.

Ahora cada texto lleva el número del informe del que sale, y no se sella un análisis si el informe ha cambiado desde que se escribió. [Detalle](registro-experimentos.md#el-10-q-nuevo-pisaba-al-anterior-22-dic)

## 2. Un modelo que opina sobre otro hace ruido; uno que comprueba, no tanto

Mi primer Auditor daba su propio veredicto. Decía que el análisis empeoraba en 96 de 130 casos, y en **24 de 24** cuando revisaba los suyos. No servía afinar el prompt: el problema era la tarea. Lo cambié por uno que solo busca cifras y afirmaciones sin apoyo en el texto, y es código, no el modelo, quien confirma sus citas. [Detalle](registro-experimentos.md#el-auditor-v1-daba-un-veredicto-y-era-ruido-oct)

## 3. El sello deja pasar cerca de la mitad de los errores de sentido

Planté errores a propósito. Un número cambiado se detecta siempre (14 de 14), porque lo busca el código. Una frase que dice lo contrario que el informe se detecta **entre el 45 % y el 58 %** de las veces, según el modelo. `VERIFICADO` quiere decir «no he encontrado nada raro», no «es correcto». [Detalle](registro-experimentos.md#errores-plantados-cuántos-errores-se-le-escapan-al-sello-17-nov)

## 4. Los dos modelos coinciden lo mismo que el azar

Coinciden en 18 de 36 empresas, y al repetir un análisis el veredicto cambia en 27 de 49. Por eso el dashboard enseña los dos votos y su desacuerdo, en vez de una media que parecería más segura de lo que es. [Detalle](registro-experimentos.md#el-veredicto-cambia-al-re-analizar)

## 5. La señal de partida no bate al mercado

La idea inicial era que varias compras de directivos a la vez anticipan una subida. En 1.077 casos desde 2018, el exceso mediano frente al índice fue del **-11 %** a 12 meses, igual que eligiendo fechas al azar. Fijé las reglas antes de mirar los datos, así que no hay forma de salvarlo a posteriori. El proyecto vale como sistema para leer y comprobar informes, no como selector de acciones. [Detalle](registro-experimentos.md#backtest-de-las-ideas-de-la-literatura-16-nov)

---

Lo que sigo sin saber está en [límites](limitaciones.md) y al [final del registro](registro-experimentos.md#lo-que-todavía-no-sé).
