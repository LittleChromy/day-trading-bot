import {
  Chart as ChartJS,
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  BarElement,
  Filler,
  Title,
  Tooltip,
  Legend,
} from 'chart.js';

// Register the chart parts before touching their defaults (the tooltip defaults
// only exist once the Tooltip plugin is registered)
ChartJS.register(CategoryScale, LinearScale, PointElement, LineElement, BarElement, Filler, Title, Tooltip, Legend);

// Chart colors matching the dark terminal theme (App.css)
export const COLORS = {
  accent: '#00d1a7',
  accentFill: 'rgba(0, 209, 167, 0.12)',
  up: '#19e28b',
  down: '#ff4d5e',
};

ChartJS.defaults.color = '#7d8a99';
ChartJS.defaults.borderColor = 'rgba(125, 138, 153, 0.12)';
ChartJS.defaults.font.family = "'JetBrains Mono', Menlo, Consolas, monospace";
ChartJS.defaults.font.size = 11;
ChartJS.defaults.plugins.tooltip.backgroundColor = '#131922';
ChartJS.defaults.plugins.tooltip.borderColor = '#2b3846';
ChartJS.defaults.plugins.tooltip.borderWidth = 1;
