# Measuring Throughput and Cost

We model steady-state batch throughput $R$ in pages per second and machine hourly price $P$ in USD.

## Cost Formulation

The steady-state cost per thousand pages is given by:

$$C_{1000} = \frac{P}{R \times 3600} \times 1000$$

For a finite batch of $N$ pages with startup overhead $S$, total job cost satisfies:

$$C_{\mathrm{job}}(N) = P \cdot \frac{S + N / R}{3600}$$
