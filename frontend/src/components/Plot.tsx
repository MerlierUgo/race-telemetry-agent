// Composant Plotly partagé.
// On passe par la factory + le bundle pré-compilé `plotly.js-dist-min` : Vite n'a pas à
// reconstruire plotly.js depuis ses sources (lourd, dépendances Node), et le chargement est
// isolé dans ce module (importé à la demande via React.lazy).
import Plotly from "plotly.js-dist-min";
import createPlotlyComponent from "react-plotly.js/factory";

const Plot = createPlotlyComponent(Plotly);

export default Plot;
